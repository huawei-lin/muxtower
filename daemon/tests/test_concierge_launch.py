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

ON = {"concierge.enabled": True}
CONFINE = ["--tools=", "--strict-mcp-config", "--allowedTools=mcp__muxtower"]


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
    assert argv[-3:] == CONFINE
    assert "--dangerously-skip-permissions" not in argv and "--add-dir" not in argv
    assert "--permission-mode" not in " ".join(argv)
    given = argv[argv.index("--model=sonnet") :]  # what the concierge's own launch gives: each in its `=` form
    assert all(a.startswith("--") and ("=" in a or a == "--strict-mcp-config") for a in given)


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
    assert "Bash" not in argv and "plan" not in argv and argv[-3:] == CONFINE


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
        assert checked_concierge(ConciergeConfig(default_model="x"), "mine.toml") is None
        kept = checked_concierge(ConciergeConfig(confine_args=["--x="], model_args=["--model"]), "mine.toml")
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
    app = make_app()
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
        assert owner_args(["--permission-mode", "plan", *given], host) == []
    assert owner_args(["--permission-mode", "plan"], host) == ["--permission-mode", "plan"]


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
