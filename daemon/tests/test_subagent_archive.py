"""Sub-agent archiving enforcement: MCP instructions/tool hints remind the starter to archive sub-agents when
done (`start_session`, `unwatch_session`, `read_session`, `SessionWatches`), and archiving a master session
cascades to active, unpinned sub-agents it started (recursively)."""

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.models import AgentState
from muxtower.sessions.live import HookState
from muxtower.sessions.models import CreateSession
from tests import screens
from tests.fakes import FakeTmux
from tests.test_inbox_mcp import _rpc, _text


def _session_token(app: FastAPI, tmux: FakeTmux, sid: str) -> str:
    tmux_session = app.state.sessions.get(sid).tmux_session
    pane = next(p for p in tmux.panes.values() if p.info.session_name == tmux_session)
    hook_token = pane.env["MUXTOWER_HOOK_TOKEN"]
    return f"session.{sid}.{hook_token}"


def _init(client: TestClient, token: str) -> dict[str, Any]:
    reply = _rpc(client, token, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {}}).json()
    return reply["result"]  # type: ignore[no-any-return]


def _list_tools(client: TestClient, token: str) -> dict[str, str]:
    reply = _rpc(client, token, "tools/list", {}).json()
    return {t["name"]: t["description"] for t in reply["result"]["tools"]}


def _call(client: TestClient, token: str, tool_name: str, **arguments: Any) -> str:
    return _text(_rpc(client, token, "tools/call", {"name": tool_name, "arguments": arguments}).json())


def _screen(app: FastAPI, tmux: FakeTmux, sid: str, screen: str) -> None:
    tmux_session = app.state.sessions.get(sid).tmux_session
    next(p for p in tmux.panes.values() if p.info.session_name == tmux_session).screen = screen
    app.state.monitor.tick()


@pytest.mark.parametrize("runtime", ["claude", "codex", "antigravity"])
def test_mcp_instructions_and_start_unwatch_read_reminders(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, runtime: str
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    app = make_app()
    client = TestClient(app)
    _, device_token = app.state.tokens.create("phone")
    lead = app.state.sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path), name="lead"))
    peer = app.state.sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path), name="peer"))
    lead_token = _session_token(app, tmux, lead.id)
    peer_token = _session_token(app, tmux, peer.id)

    # Instructions and tool descriptions call out archiving started sub-agents.
    instructions = _init(client, lead_token)["instructions"]
    assert "archive_session" in instructions and "unwatch_session" in instructions
    tools = _list_tools(client, lead_token)
    assert "archive_session" in tools["start_session"]
    assert "archive_session" in tools["unwatch_session"]

    # Starting a sub-agent as another session reminds the starter to archive it when done.
    started = _call(client, lead_token, "start_session", runtime=runtime, cwd=str(tmp_path), name="worker")
    assert "archive_session" in started
    worker_id = started.split("(", 1)[1].split(")", 1)[0]

    # Starting a session as a device (the owner) omits the sub-agent cleanup note.
    by_device = _call(client, device_token, "start_session", runtime=runtime, cwd=str(tmp_path), name="mine")
    assert "archive_session" not in by_device

    # Watching and unwatching a sub-agent reminds the starter, but not a peer.
    _call(client, lead_token, "watch_session", session_id=worker_id)
    _call(client, peer_token, "watch_session", session_id=worker_id)
    peer_unwatch = _call(client, peer_token, "unwatch_session", session_id=worker_id)
    assert peer_unwatch == "Stopped watching."
    lead_unwatch = _call(client, lead_token, "unwatch_session", session_id=worker_id)
    assert f'archive_session(session_id="{worker_id}")' in lead_unwatch

    # Reading an idle sub-agent reminds the starter, not a peer or when busy.
    app.state.sessions.live_of(worker_id).hook = HookState(state=AgentState.BUSY, at=time.monotonic())
    app.state.monitor.tick()
    assert "archive_session" not in _call(client, lead_token, "read_session", session_id=worker_id)
    app.state.sessions.live_of(worker_id).hook = HookState(state=AgentState.IDLE, at=time.monotonic())
    app.state.monitor.tick()
    lead_read = _call(client, lead_token, "read_session", session_id=worker_id)
    assert f'archive_session(session_id="{worker_id}")' in lead_read
    assert "archive_session" not in _call(client, peer_token, "read_session", session_id=worker_id)

    # Once archived, unwatching and reading no longer remind to archive.
    _call(client, lead_token, "archive_session", session_id=worker_id)
    assert _call(client, lead_token, "unwatch_session", session_id=worker_id) == "Stopped watching."
    assert "archive_session" not in _call(client, lead_token, "read_session", session_id=worker_id)


def test_watch_finished_event_adds_archive_hint_only_for_starter(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    app = make_app()
    client = TestClient(app)
    lead = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="lead"))
    peer = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="peer"))
    lead_token = _session_token(app, tmux, lead.id)
    peer_token = _session_token(app, tmux, peer.id)

    started = _call(client, lead_token, "start_session", runtime="claude", cwd=str(tmp_path), name="worker")
    worker_id = started.split("(", 1)[1].split(")", 1)[0]
    _screen(app, tmux, worker_id, screens.BUSY)

    _call(client, lead_token, "watch_session", session_id=worker_id)
    _call(client, peer_token, "watch_session", session_id=worker_id)

    # Worker finishes a turn with a reply.
    app.state.sessions.live_of(worker_id).last_message = "All checks passed."
    _screen(app, tmux, worker_id, screens.IDLE)
    app.state.watches.updates()

    lead_events = app.state.watches.recorded(lead.id, 0)
    peer_events = app.state.watches.recorded(peer.id, 0)
    assert len(lead_events) == 1 and f'archive_session(session_id="{worker_id}") when done' in lead_events[0].line
    assert len(peer_events) == 1 and "archive_session" not in peer_events[0].line


@pytest.mark.parametrize("runtime", ["claude", "codex", "antigravity"])
def test_archiving_master_cascades_to_unpinned_subagents_recursively(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, runtime: str
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    app = make_app()
    client = TestClient(app)
    _, device_token = app.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {device_token}"}

    lead = app.state.sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path), name="lead"))
    lead_token = _session_token(app, tmux, lead.id)

    # Lead starts two children; child1 starts a grandchild; child2 is pinned by the owner.
    c1 = (
        _call(client, lead_token, "start_session", runtime=runtime, cwd=str(tmp_path), name="child-1")
        .split("(", 1)[1]
        .split(")", 1)[0]
    )
    c2 = (
        _call(client, lead_token, "start_session", runtime=runtime, cwd=str(tmp_path), name="child-2")
        .split("(", 1)[1]
        .split(")", 1)[0]
    )
    c1_token = _session_token(app, tmux, c1)
    gc = (
        _call(client, c1_token, "start_session", runtime=runtime, cwd=str(tmp_path), name="grandchild")
        .split("(", 1)[1]
        .split(")", 1)[0]
    )

    app.state.directory.marks.pin(c2, True)

    # Archiving lead archives c1 and grandchild, while leaving pinned c2 active.
    archived = client.post(f"/v1/sessions/{lead.id}/archive", headers=auth)
    assert archived.status_code == 204

    assert app.state.directory.get(lead.id).archived_at is not None
    assert app.state.directory.get(c1).archived_at is not None
    assert app.state.directory.get(gc).archived_at is not None
    assert app.state.directory.get(c2).archived_at is None
    with app.state.audit.db.connect() as conn:
        cascaded = {r[0] for r in conn.execute("SELECT session_id FROM audit_log WHERE action = 'archive_child'")}
    assert cascaded == {c1, gc}


def test_cascade_archive_handles_cycles_without_looping(make_app: Callable[..., FastAPI], tmp_path: Path) -> None:
    app = make_app()
    a = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="a"))
    b = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="b"))
    app.state.directory.marks.started_by_agent(b.id, a.id, "needs")
    app.state.directory.marks.started_by_agent(a.id, b.id, "needs")

    assert app.state.archiver.archive(a.id) is True
    assert app.state.directory.get(a.id).archived_at is not None
    assert app.state.directory.get(b.id).archived_at is not None


def test_listed_does_not_retroactively_cascade_already_archived_parent(
    make_app: Callable[..., FastAPI], tmp_path: Path
) -> None:
    app = make_app()
    parent = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="old-parent"))
    child = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="kept-child"))
    # Parent archived BEFORE child was ever recorded as started_by it (simulates historical archived parent at boot).
    assert app.state.archiver.archive(parent.id) is True
    app.state.directory.marks.started_by_agent(child.id, parent.id, "needs")

    app.state.directory.list()
    assert app.state.directory.get(child.id).archived_at is None
