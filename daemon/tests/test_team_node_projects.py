from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.sessions.models import CreateSession
from muxtower.teams.placing import place_new
from tests.test_notify_text import session
from tests.test_teams import _git, _tool


@pytest.mark.parametrize("placement_first", [False, True])
def test_a_node_project_comes_from_its_report_even_when_the_hub_has_the_same_path(
    make_app: Callable[..., FastAPI], tmp_path: Path, placement_first: bool
) -> None:
    hub_repo = tmp_path / "shop"
    hub_repo.mkdir()
    _git(hub_repo, "init", "-q", "-b", "main")
    _git(hub_repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "x")
    _git(hub_repo, "remote", "add", "origin", "https://example.com/acme/hub-shop.git")
    app = make_app()
    node, _ = app.state.nodes.claim("build-box")
    node_view = session(
        id="worker", name="worker", machine=node, on_host=True, cwd=str(hub_repo),
        project="acme/node-shop", project_auto=True, project_source="git remote",
    )  # fmt: skip
    session_id = f"{node}~worker"
    client = TestClient(app)
    _, token = app.state.tokens.create("phone")
    teams = app.state.teams
    transcript_reads: list[str] = []
    teams.transcript_of = lambda sid: transcript_reads.append(sid)

    def tell(**update: Any) -> None:
        view = node_view.model_copy(update=update)
        app.state.nodes.on_event(node, "sessions", [view.model_dump(mode="json")])

    tell(project=None, project_auto=False, project_source=None)
    if placement_first:
        place_new(teams)
    team = _tool(client, token, "my_team")
    assert "acme/hub-shop" not in team
    assert session_id not in teams.repo.load()

    # A hub role can exist before the node reports a project.
    teams.set_role(session_id, "worker", None)
    tell()
    assert app.state.remote_places.wanted() == {}
    if placement_first:
        place_new(teams)
    team = _tool(client, token, "my_team")
    assert "Project acme/node-shop:" in team
    assert "acme/hub-shop" not in team
    stored = teams.repo.load()[session_id]
    assert (stored.project, stored.project_source, stored.role) == ("acme/node-shop", "git remote", "worker")
    assert not transcript_reads

    # Old automatic names, including ones this bug could have produced, stay as stored.
    teams.repo.save(replace(stored, project="acme/hub-shop"))
    restarted = make_app()
    restarted.state.nodes.on_event(node, "sessions", [node_view.model_dump(mode="json")])
    assert "Project acme/hub-shop:" in _tool(TestClient(restarted), token, "my_team")
    assert restarted.state.teams.repo.load()[session_id].project == "acme/hub-shop"


def test_a_locally_running_session_placed_on_a_node_asks_that_node_for_its_project(
    make_app: Callable[..., FastAPI], tmp_path: Path
) -> None:
    app = make_app()
    node, _ = app.state.nodes.claim("build-box")
    cwd = str(tmp_path)
    local = app.state.sessions.create(CreateSession(runtime="claude", cwd=cwd))
    directory = app.state.directory
    directory.marks.place(local.id, node, cwd)
    assert app.state.remote_places.wanted() == {local.id: (node, cwd)}
    member = app.state.teams.find(local.id)
    assert member.checkout is None
    assert app.state.teams.kept(local.id) is None
