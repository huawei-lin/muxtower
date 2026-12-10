"""A folder outside git stays a folder unless a project is set on purpose: a session started "here" with the
name its folder works out by itself stays automatic, the owner or an agent can put a set project back to
automatic."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.sessions.models import CreateSession
from muxtower.teams.checkout import checkout, project_of
from muxtower.teams.placing import place_new
from muxtower.teams.ports import Checkout
from tests.fakes import FakeTmux


def _tool(client: TestClient, token: str, tool: str, /, **arguments: Any) -> str:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}}
    result = client.post("/v1/mcp", json=body, headers={"Authorization": f"Bearer {token}"}).json()["result"]
    text: str = result["content"][0]["text"]
    return ("ERROR " if result["isError"] else "") + text


def _token_of(app: FastAPI, tmux: FakeTmux, session_id: str) -> str:
    session = app.state.directory.get(session_id)
    pane = next(p for p in tmux.panes.values() if p.info.session_name == session.tmux_session)
    config = json.load(open(pane.argv[pane.argv.index("--mcp-config") + 1]))["mcpServers"]["muxtower"]
    return str(config["headers"]["Authorization"].removeprefix("Bearer "))


def _started(app: FastAPI, text: str) -> Any:
    return app.state.teams.find(text.split("(", 1)[1].split(")", 1)[0])


def test_a_session_started_with_its_folders_own_name_stays_in_the_folder(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    client = TestClient(app)
    notes = tmp_path / "notes"
    notes.mkdir()
    lead = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(notes), name="lead"))
    me = _token_of(app, tmux, lead.id)

    same = _started(app, _tool(client, me, "start_session", cwd=str(notes), name="same", project="notes"))
    assert (same.project, same.project_source) == ("notes", "folder")  # automatic: its folder, no team
    assert app.state.teams.kept(same.session.id).project_auto is True

    other = _started(app, _tool(client, me, "start_session", cwd=str(notes), name="other", project="Launch"))
    assert (other.project, other.project_source) == ("Launch", "set")  # another name is a project, set

    # A project of the folder's name set on purpose elsewhere: a session started into it joins it as set.
    app.state.teams.set_project(lead.id, "notes")
    joined = _started(app, _tool(client, me, "start_session", cwd=str(notes), name="joined", project="notes"))
    assert (joined.project, joined.project_source) == ("notes", "set")


def test_the_owner_puts_a_set_project_back_to_its_folder(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    client = TestClient(app)
    _, device = app.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {device}"}
    notes = tmp_path / "notes"
    notes.mkdir()
    a = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(notes), name="a"))
    place_new(app.state.teams)
    # What the app's "New session here" used to send: the folder's name, as a set project.
    set_ = client.put(f"/v1/sessions/{a.id}/team", json={"project": "notes", "rename_project": False}, headers=auth)
    assert (set_.json()["project"], set_.json()["project_source"], set_.json()["project_auto"]) == (
        "notes",
        "set",
        False,
    )

    both = client.put(
        f"/v1/sessions/{a.id}/team", json={"project": "x", "project_auto": True, "role": "r"}, headers=auth
    )
    assert both.status_code == 422  # refused before anything is written
    assert app.state.teams.find(a.id).role is None and app.state.teams.find(a.id).project_source == "set"
    assert client.put(f"/v1/sessions/{a.id}/team", json={"project_auto": False}, headers=auth).status_code == 422

    back = client.put(f"/v1/sessions/{a.id}/team", json={"project_auto": True, "role": "writer"}, headers=auth).json()
    assert (back["project"], back["project_source"], back["project_auto"], back["team_role"]) == (
        "notes", "folder", True, "writer"
    )  # fmt: skip
    kept = app.state.teams.kept(a.id)
    assert (kept.project, kept.project_auto, kept.project_source) == ("notes", True, "folder")
    again = client.put(f"/v1/sessions/{a.id}/team", json={"project_auto": True}, headers=auth).json()
    assert (again["project"], again["project_source"]) == ("notes", "folder")  # nothing set: nothing changes


def test_an_agent_puts_a_project_back_to_automatic(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    client = TestClient(app)
    notes = tmp_path / "notes"
    notes.mkdir()
    lead = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(notes), name="lead"))
    me = _token_of(app, tmux, lead.id)
    _tool(client, me, "set_project", project="notes")
    assert app.state.teams.find(lead.id).project_source == "set"

    assert _tool(client, me, "set_project").startswith("ERROR")
    assert _tool(client, me, "set_project", project="x", automatic=True).startswith("ERROR")
    said = _tool(client, me, "set_project", automatic=True)
    assert "in its folder notes now, no project (automatic)" in said
    assert (app.state.teams.find(lead.id).project, app.state.teams.find(lead.id).project_source) == ("notes", "folder")


def test_one_rule_works_out_a_project_wherever_git_was_read(tmp_path: Path) -> None:
    """`checkout` (git here) and a node's or a session's git (read there) name a project by the same rule."""
    assert project_of(None, None, "/Users/dev/notes/") == project_of(None, None, "/Users/dev/notes")
    assert project_of(None, None, "/Users/dev/notes") == Checkout("notes", "folder")
    assert project_of(None, None, "C:\\work\\notes") == Checkout("notes", "folder")
    assert project_of("/Users/dev/shop", None, "/Users/dev/shop/src") == Checkout("shop", "git root")
    assert project_of("/Users/dev/shop", "acme/shop", "/x") == Checkout("acme/shop", "git remote")
    plain = tmp_path / "notes"
    plain.mkdir()
    assert checkout(str(plain)) == project_of(None, None, str(plain))
    assert checkout(str(tmp_path / "gone")) == project_of(None, None, str(tmp_path / "gone"))
