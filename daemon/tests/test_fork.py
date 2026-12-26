"""Tests for forking conversations across all runtimes, HTTP routes, Hub↔Node proxying, and MCP."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict, Forbidden, Invalid
from muxtower.infra.bus import EventBus
from muxtower.infra.db import Database
from muxtower.mcp.caller import CALLER, Caller
from muxtower.mcp.session_tools import ForkArgs
from muxtower.nodes.hub import Node, Nodes
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import PROTOCOL, REACH_TOOLS
from muxtower.nodes.repository import NodeRecord, SqliteNodeRepository
from muxtower.nodes.source import NodeOutdated, NodeSource
from muxtower.runtimes.models import AgentState
from muxtower.sessions.fork import ForkService, fork_name
from muxtower.sessions.models import Capabilities, CreateSession, ForkSession, Session, StateSource
from muxtower.sessions.ports import SessionSource
from tests.fakes import FakeTmux


def _rpc(client: TestClient, auth: dict[str, str], method: str, params: dict[str, Any] | None = None) -> Any:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return client.post("/v1/mcp", json=body, headers=auth).json()


def _attach_agent_id(app: FastAPI, session_id: str, agent_id: str) -> None:
    record = app.state.sessions.record(session_id)
    record.agent_id = agent_id
    app.state.sessions.repo.upsert(record)
    if app.state.sessions.account_readers is not None:
        app.state.sessions.account_readers.transcript = lambda _home, aid: f"/{aid}.jsonl" if aid == agent_id else None


def test_fork_name_derivation_and_truncation() -> None:
    assert fork_name("Plan the launch") == "Plan the launch (fork)"
    assert fork_name("Plan the launch (fork)") == "Plan the launch (fork)"
    assert fork_name("   ") == "session (fork)"
    long_cjk = "修复中文标题超长截断边界测试" * 10
    derived = fork_name(long_cjk)
    assert derived.endswith(" (fork)")
    assert len(derived) <= 80


@pytest.mark.parametrize(
    ("runtime", "agent_id", "expected_tokens", "dropped_tokens"),
    [
        (
            "claude-code",
            "11111111-1111-4111-8111-111111111111",
            ["--resume", "11111111-1111-4111-8111-111111111111", "--fork-session"],
            ["--resume", "--fork-session"],
        ),
        (
            "codex",
            "22222222-2222-4222-8222-222222222222",
            ["fork", "22222222-2222-4222-8222-222222222222"],
            ["fork"],
        ),
        (
            "opencode",
            "ses_33333333",
            ["--session", "ses_33333333", "--fork"],
            ["--session", "--fork"],
        ),
    ],
)
def test_fork_native_cli_runtimes(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    runtime: str,
    agent_id: str,
    expected_tokens: list[str],
    dropped_tokens: list[str],
) -> None:
    created = client.post(
        "/v1/sessions",
        json={"runtime": runtime, "cwd": str(tmp_path), "name": "work"},
        headers=auth,
    )
    assert created.status_code == 201
    parent_id = created.json()["id"]
    # Before a conversation ID is known, fork capability is false and POST /fork returns 409.
    assert created.json()["capabilities"]["fork"] is False
    assert client.post(f"/v1/sessions/{parent_id}/fork", json={}, headers=auth).status_code == 409

    _attach_agent_id(app, parent_id, agent_id)
    if runtime != "opencode":
        assert client.patch(f"/v1/sessions/{parent_id}", json={"auto_approve": True}, headers=auth).status_code == 200
    parent_view = client.get(f"/v1/sessions/{parent_id}", headers=auth).json()
    assert parent_view["capabilities"]["fork"] is True

    res = client.post(
        f"/v1/sessions/{parent_id}/fork",
        json={"prompt": "try another approach"},
        headers=auth,
    )
    assert res.status_code == 201, res.text
    forked = res.json()
    assert forked["id"] != parent_id
    assert forked["fork_of"] == parent_id
    assert forked["name"] == "work (fork)"
    assert forked["runtime"] == runtime
    assert forked["cwd"] == str(tmp_path)
    if runtime != "opencode":
        assert forked["auto_approve"] is True

    # Verify CLI argv received the exact runtime fork flags and prompt.
    child_pane = tmux.panes[(forked["tmux_socket"], forked["tmux_pane"])]
    for token in expected_tokens:
        assert token in child_pane.argv
    assert any("try another approach" in arg for arg in child_pane.argv)

    # Child's persisted record must NOT claim the parent's agent_id or replay fork flags on resume.
    child_rec = app.state.sessions.record(forked["id"])
    assert child_rec.agent_id is None
    assert child_rec.fork_of == parent_id
    assert child_rec.fork_source_id == agent_id
    for flag in dropped_tokens:
        assert flag not in (child_rec.launch_args or [])

    # Parent remains untouched with its original agent_id.
    parent_rec = app.state.sessions.record(parent_id)
    assert parent_rec.agent_id == agent_id


def test_fork_antigravity_tui_command_and_parent_agent_guard(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    parent_conv = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    child_conv = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"

    created = client.post(
        "/v1/sessions",
        json={"runtime": "antigravity", "cwd": str(tmp_path), "name": "agy-task", "permission_mode": "plan"},
        headers=auth,
    )
    assert created.status_code == 201
    parent_id = created.json()["id"]
    _attach_agent_id(app, parent_id, parent_conv)

    forker: ForkService = app.state.forker
    forker.poll_seconds = 0.02
    forker.ready_seconds = 2.0
    forker.fork_seconds = 2.0

    # Pre-seed the child pane screen as idle once created.
    orig_new_session = tmux.new_session

    def new_session_idle(*args: Any, **kwargs: Any) -> Any:
        ref = orig_new_session(*args, **kwargs)
        pane = tmux.panes[(ref.socket, ref.pane_id)]
        pane.screen = "────────────────────\n>\n────────────────────\n? for shortcuts"
        return ref

    monkeypatch.setattr(tmux, "new_session", new_session_idle)

    res = client.post(
        f"/v1/sessions/{parent_id}/fork",
        json={"prompt": "explore option B"},
        headers=auth,
    )
    assert res.status_code == 201, res.text
    forked = res.json()
    child_id = forked["id"]
    child_pane = tmux.panes[(forked["tmux_socket"], forked["tmux_pane"])]
    assert "--conversation" in child_pane.argv
    assert parent_conv in child_pane.argv
    assert "--mode" in child_pane.argv and "plan" in child_pane.argv
    # Initial prompt must NOT be passed via --prompt-interactive before /fork completes.
    assert not any("explore option B" in a for a in child_pane.argv)

    # Wait for background TUI fork thread to send /fork.
    deadline = time.monotonic() + 2.0
    while ("text", "/fork") not in child_pane.sent and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ("text", "/fork") in child_pane.sent
    assert ("key", "Enter") in child_pane.sent

    # While /fork is still pending, know_agent must ignore the parent's conversation ID.
    child_rec = app.state.sessions.record(child_id)
    app.state.sessions.know_agent(
        child_rec,
        str(
            tmp_path
            / ".gemini"
            / "antigravity-cli"
            / "brain"
            / parent_conv
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        ),
    )
    assert app.state.sessions.record(child_id).agent_id is None

    # An early hook names the resumed parent. It must not become readable in the fork's tab.
    from tests.test_agy_processes import log

    parent_log = log(parent_conv)
    parent_log.parent.mkdir(parents=True)
    parent_log.touch()
    live = app.state.sessions.live_of(child_id)
    app.state.monitor.processes = None  # no presence information until the pane takes its lock
    live.hook_transcript = str(parent_log)
    app.state.monitor.tick()
    assert live.transcript is None
    assert not app.state.sessions.get(child_id).capabilities.conversation

    # Simulate agy completing /fork and switching to the new conversation ID.
    child_pane.screen = (
        f"Forked conversation.\nTo go back, use: /resume {parent_conv}\n"
        "────────────────────\n>\n────────────────────\n? for shortcuts"
    )
    app.state.sessions.know_agent(
        child_rec,
        str(
            tmp_path
            / ".gemini"
            / "antigravity-cli"
            / "brain"
            / child_conv
            / ".system_generated"
            / "logs"
            / "transcript.jsonl"
        ),
    )
    assert app.state.sessions.record(child_id).agent_id == child_conv

    # Initial prompt is delivered after /fork completes.
    deadline = time.monotonic() + 2.0
    while ("text", "explore option B") not in child_pane.sent and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ("text", "explore option B") in child_pane.sent
    assert forked["fork_of"] == parent_id

    # After the success message, a replay of the old hint on restart must still be ignored.
    app.state.sessions.live.pop(child_id)
    restored = app.state.sessions.live_of(child_id)
    restored.hook_transcript = str(parent_log)
    app.state.monitor.tick()
    assert restored.transcript is None
    assert app.state.sessions.record(child_id).agent_id == child_conv
    child_log = log(child_conv)
    child_log.parent.mkdir(parents=True)
    child_log.write_text(
        '{"type":"USER_INPUT","source":"USER_EXPLICIT","content":"<USER_REQUEST>branch</USER_REQUEST>"}\n'
    )
    restored.hook_transcript = str(child_log)
    app.state.monitor.tick()
    conv = client.get(f"/v1/sessions/{child_id}/conversation", headers=auth).json()
    assert conv["thread"] == child_conv and [item["text"] for item in conv["items"]] == ["branch"]


def test_fork_archived_session_keeps_parent_archived(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
) -> None:
    agent_id = "44444444-4444-4444-8444-444444444444"
    created = client.post(
        "/v1/sessions",
        json={"runtime": "claude-code", "cwd": str(tmp_path), "name": "old-work"},
        headers=auth,
    ).json()
    parent_id = created["id"]
    _attach_agent_id(app, parent_id, agent_id)
    assert client.post(f"/v1/sessions/{parent_id}/archive", headers=auth).status_code == 204

    # Make resumability see the archived session's transcript as present.
    app.state.recovery.resumability.transcript = lambda _rec, _aid: str(tmp_path / f"{agent_id}.jsonl")
    archived = client.get(f"/v1/sessions/{parent_id}", headers=auth).json()
    assert archived["archived_at"] is not None
    assert archived["capabilities"]["fork"] is True

    res = client.post(f"/v1/sessions/{parent_id}/fork", json={"name": "branch-from-archive"}, headers=auth)
    assert res.status_code == 201, res.text
    forked = res.json()
    assert forked["name"] == "branch-from-archive"
    assert forked["fork_of"] == parent_id
    assert forked["archived_at"] is None
    # Parent stays archived!
    assert client.get(f"/v1/sessions/{parent_id}", headers=auth).json()["archived_at"] is not None


def test_fork_adopted_session_and_permission_mode_override(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
) -> None:
    pane = tmux.add_pane("default", "adopted-claude", "claude", cwd=str(tmp_path))
    pane.screen = "❯ "
    app.state.monitor.tick()
    parent_id = client.get("/v1/sessions", headers=auth).json()[0]["id"]
    _attach_agent_id(app, parent_id, "55555555-5555-4555-8555-555555555555")

    res = client.post(
        f"/v1/sessions/{parent_id}/fork",
        json={"permission_mode": "plan"},
        headers=auth,
    )
    assert res.status_code == 201, res.text
    forked = res.json()
    assert forked["source"] == "launched"
    assert forked["permission_mode"] == "plan"
    assert forked["fork_of"] == parent_id

    # Invalid permission mode returns 400.
    bad = client.post(f"/v1/sessions/{parent_id}/fork", json={"permission_mode": "no-such-mode"}, headers=auth)
    assert bad.status_code == 400


def test_fork_concierge_refused(app: FastAPI, client: TestClient, auth: dict[str, str], tmp_path: Path) -> None:
    created = client.post("/v1/sessions", json={"runtime": "claude-code", "cwd": str(tmp_path)}, headers=auth).json()
    sid = created["id"]
    _attach_agent_id(app, sid, "66666666-6666-4666-8666-666666666666")
    app.state.sessions.is_concierge = lambda x: x == sid
    assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["capabilities"]["fork"] is False
    assert client.post(f"/v1/sessions/{sid}/fork", json={}, headers=auth).status_code == 409


def test_node_source_rewrites_fork_of_and_gates_protocol_version(tmp_path: Path) -> None:
    db = Database(tmp_path / "muxtower.db")
    db.migrate()
    nodes = Nodes(SqliteNodeRepository(db), EventBus())
    source = NodeSource(nodes)
    now = datetime.now(UTC)

    def make_session(sid: str, fork_of: str | None = None) -> Session:
        return Session(
            id=sid,
            name="work",
            runtime="claude-code",
            cwd="/srv/app",
            source=SessionSource.LAUNCHED,
            capabilities=Capabilities(
                screen=True, conversation=True, keys=[], resize=True, terminate=True, rename=True, fork=True
            ),
            state=AgentState.IDLE,
            state_source=StateSource.HOOK,
            matched_rule=None,
            needs_attention=False,
            pending=None,
            last_message=None,
            auto_approve=False,
            can_auto_approve=True,
            created_at=now,
            updated_at=now,
            fork_of=fork_of,
        )

    rec = NodeRecord(name="mac", token_hash="h", joined_at=now)
    node = Node(record=rec, sessions={"p1": make_session("p1"), "c1": make_session("c1", fork_of="p1")})
    # Protocol 10: keeps fork capability and rewrites fork_of to hub ID.
    link10 = MagicMock(spec=NodeLink)
    link10.closed = False
    link10.protocol_version = PROTOCOL
    link10.name = "mac"
    node.link = link10
    view10 = source.view(node, node.sessions["c1"])
    assert view10.id == "mac~c1"
    assert view10.fork_of == "mac~p1"
    assert view10.capabilities.fork is True

    # Older node (protocol 9): hides fork capability and raises NodeOutdated on call.
    link9 = MagicMock(spec=NodeLink)
    link9.closed = False
    link9.protocol_version = 9
    link9.name = "mac"
    node.link = link9
    nodes.nodes["mac"] = node
    view9 = source.view(node, node.sessions["c1"])
    assert view9.capabilities.fork is False
    with pytest.raises(NodeOutdated):
        source.fork("mac", "p1", ForkSession())


def test_mcp_fork_session_tool_self_fork_security_and_idempotency(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
) -> None:
    assert "fork_session" in REACH_TOOLS
    names = {t["name"] for t in _rpc(client, auth, "tools/list")["result"]["tools"]}
    assert "fork_session" in names

    parent = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="main-work"))
    _attach_agent_id(app, parent.id, "77777777-7777-4777-8777-777777777777")

    # Non-session caller omitting session_id gets Invalid.
    tools = app.state.mcp.session_tools
    token = CALLER.set(Caller("device", None, device=True))
    try:
        with pytest.raises(Invalid, match="session_id is required"):
            tools.fork_session(ForkArgs())
    finally:
        CALLER.reset(token)

    # Session caller omitting session_id forks its own session, heads prompt, sets role, and deduplicates retries.
    token = CALLER.set(Caller(parent.id, parent.id, device=False))
    try:
        # Escalating to dangerous bypassPermissions mode is refused for an agent.
        with pytest.raises(Forbidden):
            tools.fork_session(ForkArgs(permission_mode="bypassPermissions"))

        # Shell command prefix in prompt is refused for an agent.
        with pytest.raises(Conflict):
            tools.fork_session(ForkArgs(prompt="!rm -rf /"))

        first = tools.fork_session(
            ForkArgs(name="alt-branch", prompt="try alternative", role="experiment", idempotency_key="k1")
        )
        assert "Forked main-work" in first
        assert "alt-branch" in first
        assert "Role: experiment" in first

        # Retry with same idempotency_key within 2 minutes returns the existing forked session.
        second = tools.fork_session(
            ForkArgs(name="alt-branch", prompt="try alternative", role="experiment", idempotency_key="k1")
        )
        assert second.startswith("Already started alt-branch")
    finally:
        CALLER.reset(token)

    all_sessions = app.state.directory.list()
    forks = [s for s in all_sessions if s.fork_of == parent.id]
    assert len(forks) == 1
    assert forks[0].name == "alt-branch"
    assert forks[0].team_role == "experiment"
