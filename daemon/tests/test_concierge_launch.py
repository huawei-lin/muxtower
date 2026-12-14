"""The concierge on any runtime that can host it (`concierge/launch.py`, `lifecycle.py`): confined to muxtower's MCP
tools by its runtime's `[concierge]`, reaching MCP with its own session token, started again in place of one from
before (with a device token) once, and when a setting it starts with changes; the one before is archived only once
the new one runs."""

import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.concierge.launch import command, first_prompt, owner_args
from muxtower.concierge.lifecycle import LAUNCH
from muxtower.runtimes.concierge_config import ConciergeConfig, checked_concierge
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.models import CreateSession
from tests.fakes import FakePane, FakeTmux, is_concierge, mcp_bearer

pytestmark = pytest.mark.usefixtures("signed_in")  # automatic: a signed-in runtime that can host it

ON = {"concierge.enabled": True}
CONFINE = [
    "--tools=", "--strict-mcp-config", "--allowedTools=mcp__muxtower", "--no-chrome",
    "--disallowedTools=mcp__claude-in-chrome", "--permission-mode=dontAsk", "--restricted",
]  # fmt: skip
GUARDS = frozenset({"pre_tool_use"})
GUARDED = {"guard": "pre_tool_use", "allowed_tools": ["mcp__muxtower__*"]}


def _app(make_app: Callable[..., FastAPI], tmp_path: Path, **more: object) -> FastAPI:
    return make_app(**ON, **{"concierge.cwd": tmp_path / "home"}, **more)


def _rpc(client: TestClient, token: str, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    answer: dict[str, Any] = client.post("/v1/mcp", json=body, headers={"Authorization": f"Bearer {token}"}).json()
    return answer


def _tools(client: TestClient, token: str) -> set[str]:
    return {t["name"] for t in _rpc(client, token, "tools/list")["result"]["tools"]}


def _pane(tmux: FakeTmux, session_id: str) -> FakePane:
    return next(p for p in tmux.panes.values() if p.info.session_name == f"mxt-{session_id[:8]}")


def _device_names(app: FastAPI) -> list[str]:
    return [d.name for d in app.state.tokens.list()]


def test_the_launch_is_its_runtimes_confined_command_with_none_of_new_sessions_defaults(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = _app(
        make_app, tmp_path,
        **{"launch.mode": {"claude-code": "bypassPermissions"}, "launch.args": {"claude-code": ["--add-dir", "/x"]}},
    )  # fmt: skip
    app.state.concierge.ensure()
    argv = _pane(tmux, app.state.concierge.session_id).argv
    assert argv[-len(CONFINE) :] == CONFINE  # last, Chrome off and nothing asked among them
    assert "--dangerously-skip-permissions" not in argv and "--add-dir" not in argv
    assert [a for a in argv if a.startswith("--permission-mode")] == ["--permission-mode=dontAsk"]
    given = argv[argv.index("--model=sonnet") :]  # what the concierge's own launch gives: each in its `=` form
    flags = {"--strict-mcp-config", "--no-chrome", "--restricted"}  # take no value
    assert all(a.startswith("--") and ("=" in a or a in flags) for a in given)


def test_owner_args_holding_a_reserved_option_are_dropped_whole(caplog: pytest.LogCaptureFixture) -> None:
    host = ConciergeConfig(
        confine_args=CONFINE, reserved_args=["--tools", "--mcp-config", "--allowed-tools", "--dangerously-*"]
    )
    assert owner_args(["--permission-mode", "plan"], host) == ["--permission-mode", "plan"]
    for given in (
        ["--permission-mode", "plan", "--tools", "Bash"],
        ["--mcp-config", "x.json"],
        ["--allowed-tools=Bash"],
        ["--dangerously-skip-permissions"],
    ):
        with caplog.at_level(logging.ERROR, "muxtower.concierge"):
            assert owner_args(given, host) == []
    assert "ignoring concierge.args: they hold --dangerously-*" in caplog.text
    assert "x.json" not in caplog.text  # which option only, never the values


def test_a_reserved_option_in_concierge_args_never_reaches_the_concierge(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = _app(make_app, tmp_path, **{"concierge.args": ["--permission-mode", "plan", "--tools", "Bash"]})
    app.state.concierge.ensure()
    argv = _pane(tmux, app.state.concierge.session_id).argv
    assert "Bash" not in argv and "plan" not in argv and argv[-len(CONFINE) :] == CONFINE


def test_the_model_and_instructions_come_from_its_runtime_and_none_is_none() -> None:
    host = ConciergeConfig(confine_args=["--x="], model_args=["--model={model}"])
    assert command(host, model="", instructions=None, name="A", reachable=True, extra=[]) == ["--x="]  # N3
    assert command(host, model="opus", instructions=None, name="A", reachable=True, extra=[])[0] == "--model=opus"
    with_default = host.model_copy(update={"default_model": "small"})
    assert command(with_default, model="", instructions=None, name="A", reachable=False, extra=[])[0] == "--model=small"
    # A runtime without an instructions file: they go as its first prompt, under muxtower's head.
    prompt = first_prompt("You are the assistant.", "Restarted.")
    assert prompt == "[muxtower events] You are the assistant.\n\nRestarted."
    assert first_prompt(None, None) is None


def test_a_concierge_table_that_confines_nothing_is_no_table(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR, "muxtower.runtimes"):
        assert checked_concierge(ConciergeConfig(default_model="x"), "mine.toml", GUARDS) is None
        table = ConciergeConfig(confine_args=["--x="], model_args=["--model"], **GUARDED)
        kept = checked_concierge(table, "mine.toml", GUARDS)
    assert kept is not None and kept.model_args == []  # no {model}: no model given
    assert "it has no confine_args" in caplog.text and "none of them holds {model}" in caplog.text


def test_a_device_named_concierge_is_only_a_device(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = _app(make_app, tmp_path)
    app.state.concierge.ensure()
    _, token = app.state.tokens.create("concierge")
    assert "update_inbox_item" not in _tools(TestClient(app), token)


def _old_concierge(make_app: Callable[..., FastAPI], tmp_path: Path) -> tuple[str, Path]:
    """A concierge as a release before LAUNCH 2 left it: running, its state without `launch`, a device token
    named "concierge" and the MCP file that held it."""
    before = make_app()
    old = before.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="Assistant"))
    before.state.tokens.create("concierge")
    state = tmp_path / "state"
    (state / "concierge.json").write_text(json.dumps({"session_id": old.id, "watched": []}))
    (state / "concierge").mkdir()
    (state / "concierge" / "mcp.json").write_text('{"mcpServers": {}}')
    return old.id, state


def test_one_started_before_is_started_again_once_then_archived_and_its_token_revoked(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    old, state = _old_concierge(make_app, tmp_path)
    app = _app(make_app, tmp_path)
    concierge = app.state.concierge
    assert concierge.ensure() is True
    new = concierge.session_id
    assert new != old and app.state.directory.concierge_id == new and concierge.state.launch == LAUNCH
    assert app.state.sessions.repo.get(old) is None  # archived: ended, its conversation kept
    assert "concierge" not in _device_names(app) and not (state / "concierge" / "mcp.json").exists()
    # It tells the owner why, under muxtower's head, as its first prompt.
    argv = _pane(tmux, new).argv
    assert argv[-2] == "--" and argv[-1].startswith("[muxtower events] Restarted by muxtower for the upgrade to v")
    assert "my earlier conversation is under Archived" in argv[-1]
    # Its own session token reaches MCP as the concierge.
    assert "update_inbox_item" in _tools(TestClient(app), mcp_bearer(_pane(tmux, new)))
    # Once: a second start, or the next daemon, starts nothing.
    assert concierge.ensure() is False
    assert _app(make_app, tmp_path).state.concierge.ensure() is False
    assert [p for p in tmux.panes.values() if is_concierge(p)] == [_pane(tmux, new)]


def test_one_that_cannot_start_again_leaves_the_one_before_and_its_token(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    old, state = _old_concierge(make_app, tmp_path)
    app = _app(make_app, tmp_path)
    concierge = app.state.concierge
    concierge.starts.available = lambda _runtime: False  # its agent not installed here
    assert concierge.ensure() is False
    assert concierge.session_id == old and app.state.sessions.repo.get(old) is not None
    assert "concierge" in _device_names(app) and (state / "concierge" / "mcp.json").exists()
    concierge.starts.available = lambda _runtime: True  # the next ensure (30 s later) tries again
    assert concierge.ensure() is True and concierge.session_id != old
    assert "concierge" not in _device_names(app)


def test_with_the_concierge_off_the_old_token_goes_once(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    _, state = _old_concierge(make_app, tmp_path)
    app = make_app(**{"concierge.enabled": False})
    assert "concierge" not in _device_names(app) and not (state / "concierge" / "mcp.json").exists()
    app.state.tokens.create("concierge")  # the owner pairs a device of that name later: it stays
    assert "concierge" in _device_names(make_app())


def test_a_setting_it_starts_with_starts_it_again_once_and_keeps_it_when_that_fails(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = _app(make_app, tmp_path)
    concierge = app.state.concierge
    concierge.ensure()
    first = concierge.session_id
    settings = app.state.feature_settings
    settings.change({"concierge.model": "opus"}, "phone")
    settings.change({"concierge.name": "Front desk"}, "phone")
    concierge._tell()  # once the burst has settled: one start for both
    second = concierge.session_id
    assert second != first and app.state.sessions.repo.get(first) is None
    argv = _pane(tmux, second).argv
    assert "--model=opus" in argv and "--remote-control=Front desk" in argv
    assert argv[-1].startswith("[muxtower events] Restarted by muxtower for a settings change")
    concierge._tell()
    assert concierge.session_id == second  # nothing changed since

    concierge.starts.available = lambda _runtime: False
    settings.change({"concierge.remote_control": False}, "phone")
    concierge._tell()
    assert concierge.session_id == second and app.state.sessions.repo.get(second) is not None


def test_the_runtime_row(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> None:
    app = _app(make_app, tmp_path)
    settings = app.state.feature_settings
    settings.change({"concierge.model": "opus"}, "phone")
    views = {v.key: v for v in settings.change({"concierge.runtime": "claude-code"}, "phone")}
    assert views["concierge.model"].source == "default"  # each runtime has its own default model
    assert views["concierge.runtime"].choices == ["", "claude-code"]
    assert views["concierge.runtime"].hidden  # only one runtime here can host it
    assert views["concierge.remote_control"].label == "Also reachable from the Claude apps"
    assert not views["concierge.remote_control"].hidden
    client = TestClient(app)
    _, token = app.state.tokens.create("phone")
    refused = client.patch(
        "/v1/settings", json={"values": {"concierge.runtime": "codex"}}, headers={"Authorization": f"Bearer {token}"}
    )
    assert refused.status_code == 400


def test_claude_codes_reserved_options_are_dropped_from_concierge_args() -> None:
    host = load_runtimes(None)["claude-code"].config.concierge
    assert host is not None
    for given in (["--settings", "x.json"], ["--plugin-dir=p"], ["--agents", "{}"], ["--tools=Bash"]):
        assert owner_args(["--effort=low", *given], host) == []
    assert owner_args(["--effort=low"], host) == ["--effort=low"]


def test_the_runtime_is_fixed_while_the_file_sets_its_model(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = _app(make_app, tmp_path, **{"concierge.model": "opus"})  # an override counts as the file's
    _, token = app.state.tokens.create("phone")
    refused = TestClient(app).patch(
        "/v1/settings",
        json={"values": {"concierge.runtime": "claude-code"}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert refused.status_code == 409
    assert "concierge.model is set in the config file" in refused.json()["detail"]
    assert app.state.feature_settings.settings.concierge.runtime == ""  # nothing changed


def test_claude_codes_reserved_options_are_dropped_with_the_owners_args() -> None:
    """What would undo the confinement (Chrome back, a permission mode, the owner's settings files, a plugin)
    never reaches the concierge from concierge.args: they are dropped whole."""
    host = load_runtimes(None)["claude-code"].config.concierge
    assert host is not None
    for given in (
        ["--chrome"], ["--no-chrome"], ["--permission-mode", "bypassPermissions"], ["--permission-mode=auto"],
        ["--permission-prompts=none"], ["--restricted"], ["--setting-sources=user"], ["--plugin-url=x"],
        ["--agent", "x"], ["--ide"], ["--bare"], ["--allow-dangerously-skip-permissions"],
    ):  # fmt: skip
        assert owner_args(["--effort=low", *given], host) == [], given
    assert owner_args(["--effort=low"], host) == ["--effort=low"]


def test_a_concierge_table_whose_hooks_cannot_guard_it_is_no_table(caplog: pytest.LogCaptureFixture) -> None:
    """A runtime whose harness cannot block a tool call cannot host the concierge, nor one allowing none of
    muxtower's tools; and Claude Code's own table is kept, guarded."""
    table = ConciergeConfig(confine_args=["--x="], **GUARDED)
    with caplog.at_level(logging.ERROR, "muxtower.runtimes"):
        assert checked_concierge(table, "mine.toml", frozenset()) is None
        assert checked_concierge(table.model_copy(update={"guard": None}), "mine.toml", GUARDS) is None
        assert checked_concierge(table.model_copy(update={"allowed_tools": ["Bash"]}), "mine.toml", GUARDS) is None
    assert "its hooks cannot wire guard" in caplog.text and "allowed_tools must hold" in caplog.text
    host = load_runtimes(None)["claude-code"].config.concierge
    assert host is not None and host.guard == "pre_tool_use" and "mcp__muxtower__*" in host.allowed_tools


def _forget_launched_name(app: FastAPI) -> None:
    """Its state as a release before 0.1.331 left it: the name it started with not kept."""
    app.state.concierge.state.name = None
    app.state.concierge.store.save(app.state.concierge.state)


def test_one_started_under_the_old_default_name_is_started_again_once_under_the_new_one(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    """The NAS case: the owner never set concierge.name, so it ran as "Assistant" (its Remote Control title, given
    only at launch); on the upgrade it is started again as "Concierge", and the one before archived."""
    before = _app(make_app, tmp_path)
    assert before.state.concierge.ensure() is True
    old = before.state.concierge.session_id
    _forget_launched_name(before)
    app = _app(make_app, tmp_path)
    concierge = app.state.concierge
    assert concierge.ensure() is True
    new = concierge.session_id
    assert new != old and app.state.sessions.repo.get(old) is None  # archived: under Archived, kept to read
    argv = _pane(tmux, new).argv
    assert "--remote-control=Concierge" in argv
    assert argv[-1].startswith("[muxtower events] Restarted by muxtower for its new name, Concierge")
    assert concierge.state.name == "Concierge"
    assert concierge.ensure() is False and _app(make_app, tmp_path).state.concierge.ensure() is False  # once


@pytest.mark.parametrize("where", ["file", "app"])
def test_a_name_the_owner_set_is_never_replaced_even_the_old_default(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, caplog: pytest.LogCaptureFixture, where: str
) -> None:
    """Set in the config file, or stored by the app: "Assistant" stays, nothing starts again, and the log says
    that the default changed."""
    given: dict[str, object] = {"concierge.name": "Assistant"} if where == "file" else {}
    before = _app(make_app, tmp_path, **given)
    if where == "app":
        _, token = before.state.tokens.create("phone")
        changed = TestClient(before).patch(
            "/v1/settings",
            json={"values": {"concierge.name": "Assistant"}},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert changed.status_code == 200, changed.text
    assert before.state.concierge.ensure() is True
    running = before.state.concierge.session_id
    _forget_launched_name(before)
    caplog.clear()  # the run before said it too: once a daemon run
    app = _app(make_app, tmp_path, **given)
    with caplog.at_level(logging.INFO, logger="muxtower.concierge"):
        assert app.state.concierge.ensure() is False
        app.state.concierge.ensure()
    assert app.state.concierge.session_id == running
    assert caplog.text.count("concierge.name is set to Assistant; the default is now Concierge") == 1


def test_a_name_the_owner_set_is_not_named_in_the_log(
    make_app: Callable[..., FastAPI], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = _app(make_app, tmp_path, **{"concierge.name": "Front desk"})
    with caplog.at_level(logging.INFO, logger="muxtower.concierge"):
        app.state.concierge.ensure()
    assert "the default is now" not in caplog.text
