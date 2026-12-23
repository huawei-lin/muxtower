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


def test_http_hooks_deduplicate_persisted_transcript_hints(
    app: FastAPI, client: TestClient, tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    agy_install.configure("hook", False, tmp_path / "state")
    sessions = app.state.sessions
    sid = sessions.create(CreateSession(runtime="antigravity", cwd=str(tmp_path))).id
    pane = tmux.pane(sessions.record(sid).pane)
    headers = {"X-Muxtower-Session": sid, "Authorization": "Bearer " + pane.env[HOOK_TOKEN_ENV]}

    cid1 = "11111111-2222-4333-8444-555555555555"
    cid2 = "22222222-3333-4444-8555-666666666666"
    for cid in (cid1, cid2):
        folder = tmp_path / ".gemini/antigravity-cli/brain" / cid / ".system_generated/logs"
        folder.mkdir(parents=True)
        (folder / "transcript.jsonl").write_text("")

    path1 = str(tmp_path / ".gemini/antigravity-cli/brain" / cid1 / ".system_generated/logs/transcript.jsonl")
    path2 = str(tmp_path / ".gemini/antigravity-cli/brain" / cid2 / ".system_generated/logs/transcript.jsonl")
    events_file = sessions.hook_files / f"{sid}.events"

    for _ in range(5):
        body = {"hookEventName": "PreToolUse", "conversationId": cid1, "transcriptPath": path1}
        assert client.post(agy_bridge.HOOK_PATH, json=body, headers=headers).status_code == 200
        # Simulate monitor clearing live.hook_transcript when AgyProcesses owns the presence lock.
        sessions.live_of(sid).hook_transcript = None

    lines = events_file.read_text().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["conversationId"] == cid1

    # A new conversation ID appends one more line, not duplicates.
    body2 = {"hookEventName": "PreToolUse", "conversationId": cid2, "transcriptPath": path2}
    assert client.post(agy_bridge.HOOK_PATH, json=body2, headers=headers).status_code == 200
    assert client.post(agy_bridge.HOOK_PATH, json=body2, headers=headers).status_code == 200
    lines = events_file.read_text().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[1])["conversationId"] == cid2


@pytest.mark.parametrize(
    ("screen", "state"),
    [
        (screens.AGY_INTERRUPTED, AgentState.IDLE),
        (screens.AGY_INTERRUPTED_DRAFT, AgentState.IDLE),
        (screens.AGY_REWIND, AgentState.NEEDS_ANSWER),
    ],
)
def test_escape_without_a_hook_does_not_stay_busy(
    app: FastAPI,
    client: TestClient,
    tmp_path: Path,
    tmux: FakeTmux,
    monkeypatch: pytest.MonkeyPatch,
    screen: str,
    state: AgentState,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    agy_install.configure("hook", False, tmp_path / "state")
    sessions = app.state.sessions
    sid = sessions.create(CreateSession(runtime="antigravity", cwd=str(tmp_path))).id
    pane = tmux.pane(sessions.record(sid).pane)
    headers = {"X-Muxtower-Session": sid, "Authorization": "Bearer " + pane.env[HOOK_TOKEN_ENV]}
    pane.screen = screens.AGY_BUSY
    app.state.monitor.tick()
    body = {"hookEventName": "PreInvocation"}
    assert client.post(agy_bridge.HOOK_PATH, json=body, headers=headers).status_code == 200
    assert sessions.get(sid).state == AgentState.BUSY
    pane.screen = screen  # Escape: the hooks say nothing more
    app.state.monitor.tick()
    live = sessions.live_of(sid)
    assert live.hook is not None
    live.hook.at -= 5  # past the redraw lag, well inside busy_stale_seconds
    app.state.monitor.tick()
    assert sessions.get(sid).state == state


def test_a_stopped_turn_still_drawn_does_not_hide_the_next_one(
    app: FastAPI, client: TestClient, tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    agy_install.configure("hook", False, tmp_path / "state")
    sessions = app.state.sessions
    sid = sessions.create(CreateSession(runtime="antigravity", cwd=str(tmp_path))).id
    pane = tmux.pane(sessions.record(sid).pane)
    headers = {"X-Muxtower-Session": sid, "Authorization": "Bearer " + pane.env[HOOK_TOKEN_ENV]}
    pane.screen = screens.AGY_INTERRUPTED  # not yet redrawn when the next turn's hook comes
    app.state.monitor.tick()
    body = {"hookEventName": "PreInvocation"}
    assert client.post(agy_bridge.HOOK_PATH, json=body, headers=headers).status_code == 200
    app.state.monitor.tick()
    assert sessions.get(sid).state == AgentState.BUSY
