"""The concierge is findable by other agents: list_sessions and my_team say what it is beside its name, whatever
the owner named it, and send_task reaches it as `concierge`, here or from a node's session through the hub. Which
session is the concierge comes from its service's record alone: a session named or given the role "concierge" is
neither marked nor reached so. Made-up data only."""

import contextvars
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.nodes.asked import _team_tool
from muxtower.sessions.models import CreateSession
from tests.fakes import FakeTmux
from tests.test_inbox_mcp import _token_of
from tests.test_listing import sent as node_session
from tests.test_teams import _tool

pytestmark = pytest.mark.usefixtures("signed_in")  # automatic: a signed-in runtime that can host it

MARK = "concierge (the owner's assistant)"


def _hub(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, **more: object) -> tuple[FastAPI, str]:
    """A hub with an ordinary session named, and given the role, "concierge"; the app and the worker's token."""
    app = make_app(**more)
    impostor = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="concierge"))
    worker = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker"))
    app.state.teams.set_role(impostor.id, "concierge", None)
    for s in (impostor, worker):
        app.state.teams.set_project(s.id, "home")
    app.state.impostor_id = impostor.id
    return app, _token_of(tmux, worker.tmux_session)


def _with_concierge(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> tuple[FastAPI, str, str]:
    settings = {"concierge.enabled": True, "concierge.cwd": tmp_path / "c", "concierge.name": "Front desk"}
    app, worker = _hub(make_app, tmp_path, tmux, **settings)
    assert app.state.concierge.ensure() is True
    concierge_id = str(app.state.concierge.session_id)
    app.state.teams.set_project(concierge_id, "home")
    return app, worker, concierge_id


def _line(text: str, session_id: str) -> str:
    return next(line for line in text.splitlines() if session_id in line)


def test_both_views_mark_the_concierge_whatever_its_name_and_no_other(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    app, worker, concierge_id = _with_concierge(make_app, tmp_path, tmux)
    client = TestClient(app)
    for tool in ("list_sessions", "my_team"):
        text = _tool(client, worker, tool)
        assert f"{concierge_id} · Front desk · {MARK} · " in _line(text, concierge_id), tool
        assert MARK not in _line(text, app.state.impostor_id), tool  # named and given the role: no mark
        assert text.count(MARK) == 1, tool
    own = _token_of(tmux, app.state.directory.get(concierge_id).tmux_session)
    assert concierge_id not in _tool(client, own, "list_sessions")  # not listed to itself


def test_concierge_reaches_the_concierge_not_a_session_named_so(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    app, worker, concierge_id = _with_concierge(make_app, tmp_path, tmux)
    client = TestClient(app)
    sent = _tool(client, worker, "send_task", to=" Concierge ", text="plan the launch")
    assert concierge_id in sent and not sent.startswith("ERROR"), sent
    (task,) = app.state.team_tasks.repo.involving(concierge_id, 5)
    assert task.to_id == concierge_id
    assert app.state.team_tasks.repo.involving(app.state.impostor_id, 5) == []


def test_no_concierge_says_so(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> None:
    app, worker = _hub(make_app, tmp_path, tmux)  # no concierge: the session named and given the role is not it
    client = TestClient(app)
    assert _tool(client, worker, "send_task", to="concierge", text="plan the launch") == (
        "ERROR no concierge is running"
    )
    assert app.state.team_tasks.repo.involving(app.state.impostor_id, 5) == []
    assert MARK not in _tool(client, worker, "list_sessions")


def test_a_node_session_reaches_the_hubs_concierge(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    """A node's send_task is answered by its hub (`mcp/team_tools.py` `_via_hub`, `nodes/asked.py`)."""
    app, _, concierge_id = _with_concierge(make_app, tmp_path, tmux)
    node, _ = app.state.nodes.claim("build-box")
    app.state.nodes.on_event(node, "sessions", [node_session()])  # its session s1, listed here as build-box~s1
    params = {"tool": "send_task", "arguments": {"to": "concierge", "text": "plan the launch"}, "session_id": "s1"}
    sent = contextvars.copy_context().run(_team_tool, app.state.mcp, "build-box", params)
    assert concierge_id in sent, sent
    (task,) = app.state.team_tasks.repo.involving(concierge_id, 5)
    assert task.to_id == concierge_id and task.from_id == "build-box~s1"


def test_other_agents_hand_the_concierge_work_rather_than_change_or_drive_it(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    app, worker, concierge_id = _with_concierge(make_app, tmp_path, tmux)
    client = TestClient(app)
    refused = 'ERROR that is the concierge: hand it work with send_task(to="concierge")'
    assert _tool(client, worker, "set_role", role="helper", session_id=concierge_id) == refused
    assert _tool(client, worker, "set_project", project="elsewhere", session_id=concierge_id) == refused
    assert _tool(client, worker, "set_project", automatic=True, session_id=concierge_id) == refused
    assert _tool(client, worker, "read_session", session_id=concierge_id) == refused
    kept = app.state.teams.find(concierge_id)
    assert (kept.role, kept.project) == (None, "home")  # nothing changed
    own = _token_of(tmux, app.state.directory.get(concierge_id).tmux_session)
    assert _tool(client, own, "read_session", session_id=concierge_id) == "ERROR that is you, the concierge"
    assert _tool(client, own, "set_role", role="the owner's assistant").endswith("role the owner's assistant.")
    assert _tool(client, own, "set_role", role="", session_id=concierge_id).endswith("no role now.")  # its own
