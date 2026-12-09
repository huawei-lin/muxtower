"""A session started by another session with auto-approve on (MCP start_session) inherits auto-approve
where its runtime supports it, across local sessions and nodes."""

import asyncio
import contextvars
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.approval.auto import AutoApprover
from muxtower.hooks.ports import MCP_TOKEN_ENV
from muxtower.mcp.caller import CALLER, Caller
from muxtower.mcp.session_tools import SessionTools, StartArgs
from muxtower.nodes.asked import _team_tool
from muxtower.sessions.models import CreateSession, Session, UpdateSession
from tests import screens
from tests.fakes import FakeTmux
from tests.test_inbox_mcp import _rpc, _text
from tests.test_marks import marks as _marks
from tests.test_notify_text import session as session_view


def _mcp_token(tmux: FakeTmux, tmux_session: str) -> str:
    pane = next(p for p in tmux.panes.values() if p.info.session_name == tmux_session)
    return pane.env[MCP_TOKEN_ENV]


class Hub:
    def __init__(self, make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> None:
        self.app = make_app()
        self.tmux = tmux
        self.tmp_path = tmp_path
        self.client = TestClient(self.app)
        _, token = self.app.state.tokens.create("phone")
        self.auth = {"Authorization": f"Bearer {token}"}
        lead = self.app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="lead"))
        self.lead_id = str(lead.id)
        self.lead = _mcp_token(tmux, lead.tmux_session)

    def start_as(self, token: str, name: str, **more: Any) -> tuple[str, str]:
        arguments = {"runtime": "claude", "cwd": str(self.tmp_path), "name": name, **more}
        answer = _text(_rpc(self.client, token, "tools/call", {"name": "start_session", "arguments": arguments}).json())
        assert answer.startswith(f"Started {name} ("), answer
        return answer.split("(", 1)[1].split(")", 1)[0], answer

    def set_auto_approve(self, sid: str, enabled: bool) -> dict[str, Any]:
        res = self.client.patch(f"/v1/sessions/{sid}", json={"auto_approve": enabled}, headers=self.auth)
        assert res.status_code == 200, res.text
        return res.json()  # type: ignore[no-any-return]

    def view(self, sid: str) -> dict[str, Any]:
        res = self.client.get(f"/v1/sessions/{sid}", headers=self.auth)
        assert res.status_code == 200, res.text
        return res.json()  # type: ignore[no-any-return]


@pytest.fixture
def hub(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> Hub:
    return Hub(make_app, tmp_path, tmux)


def test_sub_session_inherits_auto_approve_and_passes_it_on(hub: Hub) -> None:
    assert hub.set_auto_approve(hub.lead_id, True)["auto_approve"] is True
    capable = sorted(name for name, rt in hub.app.state.sessions.runtimes.items() if rt.config.auto_approve_states)
    assert capable
    for runtime in capable:
        child_id, answer = hub.start_as(hub.lead, f"worker-{runtime}", runtime=runtime)
        assert "NOTE:" not in answer
        assert hub.view(child_id)["auto_approve"] is True

        child_token = _mcp_token(hub.tmux, hub.app.state.sessions.get(child_id).tmux_session)
        grandchild_id, _ = hub.start_as(child_token, f"helper-{runtime}", runtime=runtime)
        assert hub.view(grandchild_id)["auto_approve"] is True


def test_sub_session_does_not_enable_auto_approve_when_parent_is_off(hub: Hub) -> None:
    child_id, _ = hub.start_as(hub.lead, "worker")
    assert hub.view(child_id)["auto_approve"] is False


def test_sub_session_with_incapable_runtime_skips_auto_approve_cleanly(hub: Hub) -> None:
    hub.set_auto_approve(hub.lead_id, True)
    child_id, answer = hub.start_as(hub.lead, "helper", runtime="opencode")
    assert "NOTE:" not in answer
    view = hub.view(child_id)
    assert view["can_auto_approve"] is False and view["auto_approve"] is False


def test_node_starter_with_auto_approve_passes_it_through_hub(hub: Hub) -> None:
    name, _ = hub.app.state.nodes.claim("build-box")
    hub.app.state.nodes.on_event(
        name, "sessions", [session_view(id="s1", auto_approve=True, can_auto_approve=True).model_dump(mode="json")]
    )
    arguments = {"runtime": "claude", "cwd": str(hub.tmp_path), "name": "from node"}
    params = {"tool": "start_session", "arguments": arguments, "session_id": "s1"}
    answer = contextvars.copy_context().run(_team_tool, hub.app.state.mcp, name, params)
    sid = answer.split("(", 1)[1].split(")", 1)[0]
    assert hub.view(sid)["auto_approve"] is True


def test_child_started_on_a_node_inherits_auto_approve(tmp_path: Path) -> None:
    parent = session_view(id="lead", auto_approve=True, can_auto_approve=True)
    sessions: dict[str, Session] = {"lead": parent}
    updates: list[tuple[str, UpdateSession]] = []

    def create(request: CreateSession) -> Session:
        made = session_view(
            id=f"{request.node}~a1", name=request.name or "web", cwd=request.cwd or "",
            node=request.node, can_auto_approve=True,
        )  # fmt: skip
        sessions[made.id] = made
        return made

    def update(session_id: str, patch: UpdateSession) -> Session:
        updates.append((session_id, patch))
        current = sessions[session_id]
        changed: dict[str, Any] = {}
        if patch.name is not None:
            changed["name"] = patch.name
        if patch.auto_approve is not None:
            changed["auto_approve"] = patch.auto_approve
        sessions[session_id] = current.model_copy(update=changed)
        return sessions[session_id]

    directory = SimpleNamespace(marks=_marks(tmp_path), get=sessions.__getitem__, update=update)
    tools = SessionTools(directory, SimpleNamespace(create=create), "hub", lambda: ["build-box"])  # type: ignore[arg-type]
    calling = CALLER.set(Caller("session lead", "lead"))
    try:
        answer = tools.start_session(StartArgs(cwd="/srv", name="web", machine="build-box"))
    finally:
        CALLER.reset(calling)
    assert "NOTE:" not in answer
    assert sessions["build-box~a1"].auto_approve is True
    assert any(sid == "build-box~a1" and patch.auto_approve is True for sid, patch in updates)


@pytest.mark.asyncio
async def test_enabling_auto_approve_approves_a_prompt_already_on_screen(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path
) -> None:
    created = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker"))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == created.tmux_session)
    pane.screen = screens.PERMISSION
    app.state.monitor.tick()
    assert pane.sent == []

    task = asyncio.create_task(AutoApprover(app.state.approvals, app.state.audit).run_loop(app.state.bus))
    await asyncio.sleep(0)
    try:
        app.state.directory.update(created.id, UpdateSession(auto_approve=True))
        for _ in range(50):
            if pane.sent:
                break
            await asyncio.sleep(0.02)
        assert pane.sent == [("key", "Down"), ("key", "Enter")]
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
