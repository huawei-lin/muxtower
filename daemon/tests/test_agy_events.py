"""Synthetic command events through the existing authenticated hook route and fake panes."""

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.hooks import agy_bridge, agy_install
from muxtower.hooks.agy import AgyHooks
from muxtower.hooks.events import apply_event
from muxtower.hooks.ports import HOOK_TOKEN_ENV, MCP_TOKEN_ENV, HookLaunch
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import CreateSession
from tests import screens
from tests.fakes import FakeTmux


@pytest.mark.parametrize("modes", [(), ("hook",), ("mcp",), ("hook", "mcp")])
def test_opt_in_launch(
    app: FastAPI, tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, modes: tuple[agy_install.Mode, ...]
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    for mode in modes:
        agy_install.configure(mode, False, tmp_path / "state")
    sessions = app.state.sessions
    sid = sessions.create(CreateSession(runtime="antigravity", cwd=str(tmp_path))).id
    pane = tmux.pane(sessions.record(sid).pane)
    assert pane.launch_file_mode == 0o600
    assert (sessions.hook_files / f"{sid}.events").read_bytes() == b""
    for key in HOOK_TOKEN_ENV, agy_bridge.HOOK_URL_ENV, MCP_TOKEN_ENV, agy_bridge.MCP_URL_ENV:
        assert key not in pane.tmux_env
        assert (key in pane.env) == (("mcp" if "MCP" in key else "hook") in modes)
        if key in pane.env:
            assert pane.env[key] not in " ".join(pane.command)
    assert pane.env.get(agy_bridge.HOOK_SESSION_ENV) == (sid if "hook" in modes else None)
    assert pane.env.get(agy_bridge.MCP_SESSION_ENV) == (sid if "mcp" in modes else None)
    if "mcp" in modes:
        assert pane.env[MCP_TOKEN_ENV].startswith(f"session.{sid}.")
        assert pane.env[agy_bridge.MCP_URL_ENV].endswith("/v1/mcp")
    if "hook" in modes:
        assert sessions.holds_token(sid, pane.env[HOOK_TOKEN_ENV])
        assert pane.env[agy_bridge.HOOK_URL_ENV].endswith(agy_bridge.HOOK_PATH)


def test_no_endpoint_no_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agy_install, "enabled", lambda folder, mode: True)
    launch = HookLaunch("example", "sample", "http://example.com:8000/v1/hooks/agy-events", tmp_path / "hooks")
    assert AgyHooks().launch_env(launch) == {}
    assert not launch.files.exists()


@pytest.mark.parametrize(
    ("body", "state", "background"),
    [
        ({"hookEventName": "SessionStart"}, AgentState.IDLE, False),
        ({"hookEventName": "PreInvocation"}, AgentState.BUSY, False),
        ({"hookEventName": "PostInvocation"}, AgentState.BUSY, False),
        ({"hookEventName": "PostToolUse"}, AgentState.BUSY, False),
        ({"hookEventName": "Stop", "fullyIdle": False}, AgentState.BUSY, True),
        ({"hookEventName": "Stop", "fullyIdle": True}, AgentState.IDLE, False),
        ({"hookEventName": "Stop", "terminationReason": "USER_CANCELED"}, AgentState.IDLE, False),
        ({"hookEventName": "Stop", "terminationReason": "ERROR", "fullyIdle": False}, AgentState.ERROR, False),
    ],
)
def test_lifecycle(body: dict[str, object], state: AgentState, background: bool) -> None:
    event = AgyHooks().event(json.dumps({**body, "error": "private details"}).encode())
    result = apply_event(None, event)
    assert result is not None and result.state == state and result.background is background
    assert "private details" not in result.dump()


def test_route_ignores_untrusted_fields(
    app: FastAPI, client: TestClient, tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    agy_install.configure("hook", False, tmp_path / "state")
    sessions = app.state.sessions
    sid = sessions.create(CreateSession(runtime="antigravity", cwd=str(tmp_path))).id
    pane = tmux.pane(sessions.record(sid).pane)
    headers = {"X-Muxtower-Session": sid, "Authorization": "Bearer invalid"}
    body = {
        "hookEventName": "PreToolUse",
        "hook_event_name": "PermissionRequest",
        "toolCall": {"name": "ask_question", "args": {"questions": ["private"]}},
        "conversationId": "other",
        "session_id": "other",
        "cwd": str(tmp_path),
        "transcriptPath": str(tmp_path / "other.jsonl"),
        "last_assistant_message": "private",
    }
    live = sessions.live_of(sid)
    assert client.post(agy_bridge.HOOK_PATH, json=body, headers=headers).status_code == 401
    assert live.hook is None
    headers["Authorization"] = "Bearer " + pane.env[HOOK_TOKEN_ENV]
    assert client.post(agy_bridge.HOOK_PATH, json=body, headers=headers).status_code == 200
    assert live.hook_transcript is None and live.last_message is None
    assert sessions.get(sid).state == AgentState.BUSY
    assert sessions.get(sid).pending is None
    previous = sessions.get(sid).updated_at
    for bad in ({"hookEventName": "Stop", "rootConversationId": "parent"}, {"hookEventName": "PermissionRequest"}):
        assert client.post(agy_bridge.HOOK_PATH, json={**body, **bad}, headers=headers).status_code == 422
        assert sessions.get(sid).updated_at == previous
    pane.screen = screens.AGY_TRUST
    app.state.monitor.tick()
    assert sessions.get(sid).state == AgentState.NEEDS_TRUST
    assert not pane.sent
