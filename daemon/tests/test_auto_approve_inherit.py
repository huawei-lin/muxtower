"""A session started by another session (MCP start_session) inherits its parent's runtime, permission mode
(including bypass / full-access, even across runtimes), same-machine account ID, and auto-approve setting
where supported, across local sessions and nodes."""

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
    def __init__(self, make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, **settings: Any) -> None:
        self.app = make_app(**settings)
        self.tmux = tmux
        self.tmp_path = tmp_path
        self.client = TestClient(self.app)
        _, token = self.app.state.tokens.create("phone")
        self.auth = {"Authorization": f"Bearer {token}"}
        lead = self.app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="lead"))
        self.lead_id = str(lead.id)
        self.lead = _mcp_token(tmux, lead.tmux_session)

    def start_as(self, token: str, name: str, **more: Any) -> tuple[str, str]:
        arguments: dict[str, Any] = {"cwd": str(self.tmp_path), "name": name, **more}
        answer = _text(_rpc(self.client, token, "tools/call", {"name": "start_session", "arguments": arguments}).json())
        assert answer.startswith(f"Started {name} ("), answer
        return answer.split("(", 1)[1].split(")", 1)[0], answer

    def call_start(self, token: str, **arguments: Any) -> dict[str, Any]:
        return _rpc(self.client, token, "tools/call", {"name": "start_session", "arguments": arguments}).json()  # type: ignore[no-any-return]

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


def test_sub_session_inherits_auto_approve_and_passes_it_on(hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    from muxtower.hooks import agy_install

    monkeypatch.setenv("HOME", str(hub.tmp_path))  # Antigravity's children need its bridge, installed here only
    agy_install.configure("mcp", False, hub.tmp_path / "state")
    assert hub.set_auto_approve(hub.lead_id, True)["auto_approve"] is True
    capable = sorted(name for name, rt in hub.app.state.sessions.runtimes.items() if rt.config.auto_approve_states)
    assert capable
    for runtime in capable:
        child_id, answer = hub.start_as(hub.lead, f"worker-{runtime}", runtime=runtime)
        assert "NOTE:" not in answer
        assert hub.view(child_id)["auto_approve"] is True

        child_token = _mcp_token(hub.tmux, hub.app.state.sessions.get(child_id).tmux_session)
        grandchild_id, _ = hub.start_as(child_token, f"helper-{runtime}")
        assert hub.view(grandchild_id)["auto_approve"] is True
        assert hub.view(grandchild_id)["runtime"] == runtime  # runtime inherited too


def test_sub_session_does_not_enable_auto_approve_when_parent_is_off(hub: Hub) -> None:
    child_id, _ = hub.start_as(hub.lead, "worker")
    assert hub.view(child_id)["auto_approve"] is False


def test_sub_session_with_incapable_runtime_skips_auto_approve_cleanly(hub: Hub) -> None:
    hub.set_auto_approve(hub.lead_id, True)
    child_id, answer = hub.start_as(hub.lead, "helper", runtime="opencode")
    assert "NOTE:" not in answer
    view = hub.view(child_id)
    assert view["can_auto_approve"] is False and view["auto_approve"] is False


def test_bypass_parent_inherits_permission_mode_transitively_and_across_runtimes(
    hub: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    from muxtower.hooks import agy_install

    monkeypatch.setenv("HOME", str(hub.tmp_path))
    agy_install.configure("mcp", False, hub.tmp_path / "state")
    dangerous_by_runtime = {
        name: next(m.id for m in rt.config.permission_modes if m.dangerous)
        for name, rt in hub.app.state.sessions.runtimes.items()
        if any(m.dangerous for m in rt.config.permission_modes)
    }
    assert len(dangerous_by_runtime) >= 2
    runtimes = sorted(dangerous_by_runtime)
    for runtime in runtimes:
        bypass = dangerous_by_runtime[runtime]
        parent = hub.app.state.sessions.create(
            CreateSession(runtime=runtime, cwd=str(hub.tmp_path), name=f"lead-{runtime}", permission_mode=bypass)
        )
        assert parent.permission_mode == bypass
        parent_token = _mcp_token(hub.tmux, parent.tmux_session)

        # Omitting runtime & permission_mode inherits both, even with agents_may_escalate=False.
        child_id, _ = hub.start_as(parent_token, f"child-{runtime}")
        child = hub.view(child_id)
        assert child["runtime"] == runtime and child["permission_mode"] == bypass

        # Transitive: child passes bypass on to grandchild.
        child_token = _mcp_token(hub.tmux, hub.app.state.sessions.get(child_id).tmux_session)
        grandchild_id, _ = hub.start_as(child_token, f"grand-{runtime}")
        assert hub.view(grandchild_id)["permission_mode"] == bypass

        # Cross-runtime bypass: bypass parent starting another runtime maps to that runtime's dangerous mode.
        other = next(r for r in runtimes if r != runtime)
        cross_id, _ = hub.start_as(parent_token, f"cross-{runtime}-{other}", runtime=other)
        cross = hub.view(cross_id)
        assert cross["runtime"] == other and cross["permission_mode"] == dangerous_by_runtime[other]


def test_parent_permission_mode_allows_downgrade_and_still_blocks_escalation(hub: Hub) -> None:
    bypass_parent = hub.app.state.sessions.create(
        CreateSession(runtime="claude-code", cwd=str(hub.tmp_path), name="bp", permission_mode="bypassPermissions")
    )
    bp_token = _mcp_token(hub.tmux, bypass_parent.tmux_session)
    # Explicit downgrade or agent's own settings overrides inherited bypass.
    planned_id, _ = hub.start_as(bp_token, "planner", permission_mode="plan")
    assert hub.view(planned_id)["permission_mode"] == "plan"
    own_id, _ = hub.start_as(bp_token, "own", permission_mode="agent")
    assert hub.view(own_id)["permission_mode"] is None

    # Non-bypass parent inherits its own mode (acceptEdits) and still cannot escalate to bypass or auto.
    edits_parent = hub.app.state.sessions.create(
        CreateSession(runtime="claude-code", cwd=str(hub.tmp_path), name="ep", permission_mode="acceptEdits")
    )
    ep_token = _mcp_token(hub.tmux, edits_parent.tmux_session)
    inherited_id, _ = hub.start_as(ep_token, "edits-child")
    assert hub.view(inherited_id)["permission_mode"] == "acceptEdits"
    refused = hub.call_start(ep_token, cwd=str(hub.tmp_path), name="bad", permission_mode="bypassPermissions")
    assert refused["result"]["isError"] is True
    assert "owner's to choose" in _text(refused)


def test_account_id_inherits_only_on_same_machine_and_runtime(tmp_path: Path) -> None:
    parent = session_view(
        id="lead", runtime="claude-code", account_id="work", node=None, permission_mode="bypassPermissions"
    )
    sessions: dict[str, Session] = {"lead": parent}
    made: list[CreateSession] = []

    def create(request: CreateSession) -> Session:
        made.append(request)
        sid = f"{request.node}~c{len(made)}" if request.node else f"c{len(made)}"
        session = session_view(
            id=sid, runtime=request.runtime, cwd=request.cwd or "", node=request.node,
            account_id=request.account_id, permission_mode=request.permission_mode,
        )  # fmt: skip
        sessions[sid] = session
        return session

    directory = SimpleNamespace(marks=_marks(tmp_path), get=sessions.__getitem__)
    tools = SessionTools(directory, SimpleNamespace(create=create), "hub", lambda: ["build-box"])  # type: ignore[arg-type]
    calling = CALLER.set(Caller("session lead", "lead"))
    try:
        tools.start_session(StartArgs(cwd="/srv", name="same"))
        tools.start_session(StartArgs(cwd="/srv", name="other-rt", runtime="codex"))
        tools.start_session(StartArgs(cwd="/srv", name="other-box", machine="build-box"))
        tools.start_session(StartArgs(cwd="/srv", name="resumed", resume="conv-123"))
        tools.start_session(StartArgs(cwd="/srv", name="explicit", account_id="personal"))
    finally:
        CALLER.reset(calling)

    first = (made[0].runtime, made[0].account_id, made[0].permission_mode)
    assert first == ("claude-code", "work", "bypassPermissions")
    assert (made[1].runtime, made[1].account_id) == ("codex", None)
    assert (made[2].node, made[2].account_id) == ("build-box", None)
    assert (made[3].resume, made[3].account_id) == ("conv-123", None)
    assert made[4].account_id == "personal"


def test_node_starter_passes_auto_approve_runtime_and_bypass_through_hub(hub: Hub) -> None:
    name, _ = hub.app.state.nodes.claim("build-box")
    hub.app.state.nodes.on_event(
        name,
        "sessions",
        [
            session_view(
                id="s1", runtime="codex", permission_mode="full-access", auto_approve=True, can_auto_approve=True
            ).model_dump(mode="json")
        ],
    )
    arguments = {"cwd": str(hub.tmp_path), "name": "from node"}
    params = {"tool": "start_session", "arguments": arguments, "session_id": "s1"}
    answer = contextvars.copy_context().run(_team_tool, hub.app.state.mcp, name, params)
    sid = answer.split("(", 1)[1].split(")", 1)[0]
    child = hub.view(sid)
    assert (child["runtime"], child["permission_mode"], child["auto_approve"]) == ("codex", "full-access", True)


def test_child_started_on_a_node_inherits_auto_approve_and_bypass(tmp_path: Path) -> None:
    parent = session_view(
        id="lead", runtime="claude-code", permission_mode="bypassPermissions", auto_approve=True, can_auto_approve=True
    )
    sessions: dict[str, Session] = {"lead": parent}
    made: list[CreateSession] = []
    updates: list[tuple[str, UpdateSession]] = []

    def create(request: CreateSession) -> Session:
        made.append(request)
        session = session_view(
            id=f"{request.node}~a1", name=request.name or "web", cwd=request.cwd or "",
            node=request.node, runtime=request.runtime, permission_mode=request.permission_mode,
            can_auto_approve=True,
        )  # fmt: skip
        sessions[session.id] = session
        return session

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
    assert made[0].permission_mode == "bypassPermissions"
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
