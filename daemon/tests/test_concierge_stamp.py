"""The concierge's launch stamp (`concierge/stamp.py`): a running concierge started under another confinement (the
guard's code, how it is run, its runtime's [concierge], the tools allowed) is started again, once, with no raise of
`LAUNCH` needed."""

import json
from collections.abc import Callable
from pathlib import Path
from types import MappingProxyType

import pytest
from fastapi import FastAPI

from muxtower.concierge import stamp
from muxtower.concierge.lifecycle import LAUNCH
from muxtower.hooks.claude_code import ClaudeCodeHooks, hook_settings
from muxtower.sessions.models import CreateSession
from tests.fakes import FakeTmux, is_concierge

pytestmark = pytest.mark.usefixtures("signed_in")  # automatic: a signed-in runtime that can host it

ON = {"concierge.enabled": True}


def _app(make_app: Callable[..., FastAPI], tmp_path: Path) -> FastAPI:
    return make_app(**ON, **{"concierge.cwd": tmp_path / "home"})


def _started(make_app: Callable[..., FastAPI], tmp_path: Path) -> tuple[FastAPI, str]:
    app = _app(make_app, tmp_path)
    assert app.state.concierge.ensure() is True
    return app, app.state.concierge.session_id


def _running(tmux: FakeTmux) -> int:
    return len([p for p in tmux.panes.values() if is_concierge(p)])


def test_an_unchanged_confinement_starts_nothing_again_and_its_stamp_holds_across_restarts(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app, first = _started(make_app, tmp_path)
    saved = json.loads((tmp_path / "state" / "concierge.json").read_text())
    assert saved["stamp"].startswith(f"{LAUNCH}:") and saved["launch"] == LAUNCH
    assert app.state.concierge.ensure() is False
    again = _app(make_app, tmp_path)  # the next daemon, on the same state
    assert again.state.concierge.ensure() is False and again.state.concierge.session_id == first
    assert _running(tmux) == 1


def test_a_changed_guard_starts_it_again_once(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, first = _started(make_app, tmp_path)
    changed = tmp_path / "guard.py"
    changed.write_bytes(stamp.GUARD.read_bytes() + b"\n# hardened\n")
    monkeypatch.setattr(stamp, "GUARD", changed)
    concierge = app.state.concierge
    assert concierge.ensure() is True and concierge.session_id != first
    assert app.state.sessions.repo.get(first) is None  # archived once the new one runs
    assert concierge.ensure() is False and _app(make_app, tmp_path).state.concierge.ensure() is False
    assert _running(tmux) == 1


def test_a_changed_allowlist_starts_it_again_once(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app, first = _started(make_app, tmp_path)
    sessions = app.state.sessions
    tools = sessions.muxtower_tools
    assert tools is not None
    sessions.muxtower_tools = lambda: [*tools(), "a_tool_added_since"]
    concierge = app.state.concierge
    assert concierge.ensure() is True and concierge.session_id != first
    assert concierge.ensure() is False
    assert _running(tmux) == 1


def test_a_changed_runtime_confinement_changes_the_stamp(make_app: Callable[..., FastAPI], tmp_path: Path) -> None:
    runtime = _app(make_app, tmp_path).state.sessions.runtimes["claude-code"]
    table = runtime.config.concierge
    assert table is not None
    before = stamp.launch_stamp(LAUNCH, runtime, None)
    assert stamp.launch_stamp(LAUNCH, runtime, None) == before
    for key, value in (("confine_args", ["--tools="]), ("allowed_tools", ["*"]), ("reserved_args", [])):
        changed = runtime.config.model_copy(update={"concierge": table.model_copy(update={key: value})})
        runtime.config, kept = changed, runtime.config
        assert stamp.launch_stamp(LAUNCH, runtime, None) != before, key
        runtime.config = kept
    for key, value in (("name_args", ["--title", "{name}"]), ("prompt_args", ["-p", "{prompt}"]), ("binary", "c2")):
        runtime.config, kept = runtime.config.model_copy(update={key: value}), runtime.config
        assert stamp.launch_stamp(LAUNCH, runtime, None) != before, key  # what else goes on its command line
        runtime.config = kept
    assert stamp.launch_stamp(LAUNCH + 1, runtime, None) != before


@pytest.mark.parametrize("launch", [2, LAUNCH])  # 0.1.322 and 0.1.323 kept no stamp
def test_one_started_by_a_release_before_stamps_is_started_again_once(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, launch: int
) -> None:
    app, first = _started(make_app, tmp_path)
    path = tmp_path / "state" / "concierge.json"
    saved = json.loads(path.read_text())
    saved["launch"] = launch
    del saved["stamp"]
    path.write_text(json.dumps(saved))
    later = _app(make_app, tmp_path)
    concierge = later.state.concierge
    assert concierge.ensure() is True and concierge.session_id != first
    assert concierge.ensure() is False and _app(make_app, tmp_path).state.concierge.ensure() is False
    assert _running(tmux) == 1


def test_its_settings_file_turns_off_inline_shell_and_a_change_to_them_starts_it_again_once(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A skill's or custom command's inline shell (!`…`) runs before any tool call, so its guard never sees it:
    the concierge's own --settings file turns it off (`disableSkillShellExecution`), a normal session's does not.
    Those settings are part of its stamp: from a release before them, it is started again once."""
    app, first = _started(make_app, tmp_path)

    def settings_of(session_id: str) -> dict[str, object]:
        pane = next(p for p in tmux.panes.values() if p.env.get("MUXTOWER_SESSION_ID") == session_id)
        loaded: dict[str, object] = json.loads(Path(pane.argv[pane.argv.index("--settings") + 1]).read_text())
        return loaded

    concierge_settings = settings_of(first)
    assert concierge_settings["disableSkillShellExecution"] is True and "PreToolUse" in concierge_settings["hooks"]  # type: ignore[operator]
    worker = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker"))
    assert "disableSkillShellExecution" not in settings_of(worker.id)
    monkeypatch.setattr(ClaudeCodeHooks, "guarded_settings", MappingProxyType({}))  # as a release before them
    concierge = app.state.concierge
    assert concierge.ensure() is True and concierge.session_id != first
    assert app.state.sessions.repo.get(first) is None
    assert "disableSkillShellExecution" not in settings_of(concierge.session_id)  # the file says what the stamp holds
    assert concierge.ensure() is False
    assert _running(tmux) == 1


def test_a_hooks_key_among_its_settings_never_replaces_the_guard() -> None:
    """The hooks are written after the guarded settings: a "hooks" key among them (a future setting, a mistake)
    cannot drop the guard, which stays first on PreToolUse."""
    rogue = MappingProxyType({"disableSkillShellExecution": True, "hooks": {"PreToolUse": []}})
    written = hook_settings("relay", "guard", rogue)
    assert written["disableSkillShellExecution"] is True
    first = written["hooks"]["PreToolUse"][0]["hooks"][0]
    assert first["command"] == "guard" and first["onFailure"] == "block"
    assert written["hooks"]["PreToolUse"][1]["hooks"][0]["command"] == "relay"
