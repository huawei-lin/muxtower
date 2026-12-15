"""The concierge's launch stamp (`concierge/stamp.py`): a running concierge started under another confinement (the
guard's code, how it is run, its runtime's [concierge] with its tool patterns) is started again, once, with no raise of
`LAUNCH` needed; a new muxtower tool is not a new confinement: it reaches the running one's guard file in place."""

import json
import logging
import os
import stat
import threading
from collections.abc import Callable
from pathlib import Path
from types import MappingProxyType

import pytest
from fastapi import FastAPI

from muxtower.concierge import stamp
from muxtower.concierge.lifecycle import LAUNCH
from muxtower.hooks.claude_code import ClaudeCodeHooks, hook_settings
from muxtower.hooks.guard import decide
from muxtower.hooks.guard_file import guard_file, read_guard
from muxtower.sessions.models import CreateSession
from tests.fakes import FakeTmux, is_concierge
from tests.test_concierge_guard import _event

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


NEW_TOOL = "mcp__muxtower__a_tool_added_since"


def _guard_file(app: FastAPI, session_id: str) -> Path:
    return guard_file(app.state.sessions.hook_files, session_id)


def test_a_new_muxtower_tool_keeps_it_running_and_reaches_its_guard_file_in_place(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """0.1.337's `versions` tool started the concierge again (its context and its Remote Control conversation lost):
    muxtower's tools expanded to their names were in the stamp. Now the stamp stays, and the running concierge's
    guard file is brought to the new names in place; the guard, which reads it on every call, lets the new tool go
    on at once."""
    app, first = _started(make_app, tmp_path)
    concierge, sessions = app.state.concierge, app.state.sessions
    stamped = json.loads((tmp_path / "state" / "concierge.json").read_text())["stamp"]
    target = _guard_file(app, first)
    assert NEW_TOOL not in read_guard(target)  # type: ignore[operator]
    assert decide(str(target), _event(NEW_TOOL)) is not None  # a name absent from its file is denied
    tools = sessions.muxtower_tools
    assert tools is not None
    sessions.muxtower_tools = lambda: [*tools(), "a_tool_added_since"]
    with caplog.at_level(logging.INFO, logger="muxtower.concierge"):
        assert concierge.ensure() is False
    assert concierge.session_id == first and _running(tmux) == 1
    assert json.loads((tmp_path / "state" / "concierge.json").read_text())["stamp"] == stamped
    assert NEW_TOOL in read_guard(target)  # type: ignore[operator]
    assert decide(str(target), _event(NEW_TOOL)) is None
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert f"now allows {NEW_TOOL}" in caplog.text
    held = target.stat().st_ino
    assert concierge.ensure() is False and target.stat().st_ino == held  # nothing new: not written again
    # Read at each ensure, never remembered: a file edited or removed since is put right, with no restart.
    want = read_guard(target)
    target.write_text(json.dumps({"allowed": ["mcp__muxtower__approve"]}))
    assert concierge.ensure() is False and read_guard(target) == want
    target.unlink()
    assert concierge.ensure() is False and read_guard(target) == want
    assert concierge.session_id == first and _running(tmux) == 1
    # The next daemon has the tools it had: the name goes again, said so, and still nothing starts.
    caplog.clear()
    later = _app(make_app, tmp_path)
    with caplog.at_level(logging.INFO, logger="muxtower.concierge"):
        assert later.state.concierge.ensure() is False
    assert later.state.concierge.session_id == first and _running(tmux) == 1
    assert NEW_TOOL not in read_guard(target)  # type: ignore[operator]
    assert decide(str(target), _event(NEW_TOOL)) is not None
    assert f"no longer {NEW_TOOL}" in caplog.text


def test_a_changed_allowed_tools_pattern_still_starts_it_again_once(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app, first = _started(make_app, tmp_path)
    runtime = app.state.sessions.runtimes["claude-code"]
    table = runtime.config.concierge
    assert table is not None
    narrower = table.model_copy(update={"allowed_tools": ["mcp__muxtower__*"]})
    runtime.config = runtime.config.model_copy(update={"concierge": narrower})
    concierge = app.state.concierge
    assert concierge.ensure() is True and concierge.session_id != first
    assert "ToolSearch" not in read_guard(_guard_file(app, concierge.session_id))  # type: ignore[operator]
    assert concierge.ensure() is False
    assert _running(tmux) == 1


@pytest.mark.parametrize("added", [False, True])
def test_one_stamped_by_0_1_339_keeps_running_and_takes_todays_stamp(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, added: bool
) -> None:
    """Its stamp held the tools expanded, as its guard file has them: the same confinement, so it is not started
    again for this upgrade (nor for a tool this release adds, which reaches its guard file)."""
    app, first = _started(make_app, tmp_path)
    runtime = app.state.sessions.runtimes["claude-code"]
    path = tmp_path / "state" / "concierge.json"
    saved = json.loads(path.read_text())
    saved["stamp"] = stamp.legacy_stamp(LAUNCH, runtime, app.state.sessions.guard_of(first))
    path.write_text(json.dumps(saved))
    later = _app(make_app, tmp_path)
    if added:
        tools = later.state.sessions.muxtower_tools
        later.state.sessions.muxtower_tools = lambda: [*tools(), "a_tool_added_since"]
    concierge = later.state.concierge
    assert concierge.ensure() is False and concierge.session_id == first
    assert json.loads(path.read_text())["stamp"] == stamp.launch_stamp(LAUNCH, runtime)
    assert (NEW_TOOL in read_guard(_guard_file(later, first))) is added  # type: ignore[operator]
    assert _running(tmux) == 1


def test_one_stamped_by_0_1_339_under_another_confinement_is_started_again(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app, first = _started(make_app, tmp_path)
    runtime = app.state.sessions.runtimes["claude-code"]
    path = tmp_path / "state" / "concierge.json"
    saved = json.loads(path.read_text())
    saved["stamp"] = stamp.legacy_stamp(LAUNCH, runtime, ["mcp__muxtower__approve", "Bash"])  # not what it has
    path.write_text(json.dumps(saved))
    concierge = _app(make_app, tmp_path).state.concierge
    assert concierge.ensure() is True and concierge.session_id != first
    assert _running(tmux) == 1


def test_the_guard_file_is_replaced_whole_never_missing_or_half_written(
    make_app: Callable[..., FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every rewrite moves a complete 0600 file over the old one (os.replace): at that moment the old file is
    still there, whole, and nothing ever removes it; a reader deciding all along never fails."""
    app, first = _started(make_app, tmp_path)
    sessions = app.state.sessions
    target = _guard_file(app, first)
    names = sessions.guard_of(first)
    assert names is not None
    seen: list[tuple[list[str] | None, list[str] | None, int]] = []
    real_replace = os.replace

    def replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        if Path(dst) == target:
            seen.append((read_guard(target), read_guard(Path(src)), stat.S_IMODE(os.stat(src).st_mode)))
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    assert sessions.update_guard(first, (*names, NEW_TOOL)) == ([NEW_TOOL], [])
    assert seen == [(names, [*names, NEW_TOOL], 0o600)]
    monkeypatch.setattr(os, "replace", real_replace)

    failures: list[str] = []
    done = threading.Event()

    def read() -> None:
        while not done.is_set():
            if (why := decide(str(target), _event("mcp__muxtower__list_sessions"))) is not None:
                failures.append(why)

    reader = threading.Thread(target=read)
    reader.start()
    try:
        for i in range(200):
            sessions.update_guard(first, (*names, f"mcp__muxtower__tool_{i}"))
    finally:
        done.set()
        reader.join()
    assert failures == []
    assert [p.name for p in target.parent.iterdir() if p.name.startswith(f".{target.name}.")] == []


def test_a_changed_runtime_confinement_changes_the_stamp(make_app: Callable[..., FastAPI], tmp_path: Path) -> None:
    runtime = _app(make_app, tmp_path).state.sessions.runtimes["claude-code"]
    table = runtime.config.concierge
    assert table is not None
    before = stamp.launch_stamp(LAUNCH, runtime)
    assert stamp.launch_stamp(LAUNCH, runtime) == before
    for key, value in (("confine_args", ["--tools="]), ("allowed_tools", ["*"]), ("reserved_args", [])):
        changed = runtime.config.model_copy(update={"concierge": table.model_copy(update={key: value})})
        runtime.config, kept = changed, runtime.config
        assert stamp.launch_stamp(LAUNCH, runtime) != before, key
        runtime.config = kept
    for key, value in (("name_args", ["--title", "{name}"]), ("prompt_args", ["-p", "{prompt}"]), ("binary", "c2")):
        runtime.config, kept = runtime.config.model_copy(update={key: value}), runtime.config
        assert stamp.launch_stamp(LAUNCH, runtime) != before, key  # what else goes on its command line
        runtime.config = kept
    assert stamp.launch_stamp(LAUNCH + 1, runtime) != before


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
