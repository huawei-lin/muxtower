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
    assert (stored.project, stored.role) == (None, "worker")
    assert teams.find(session_id).project_source == "git remote"
    assert not transcript_reads

    # Old automatic names, including ones this bug could have produced, stay as stored.
    teams.repo.save(replace(stored, project="acme/hub-shop", project_auto=True, project_source="git remote"))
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


@pytest.mark.parametrize(
    ("first", "first_source", "later", "later_source"),
    [
        ("Old assignment", "set", "New assignment", "set"),
        ("shop", "folder", "acme/shop", "git remote"),
    ],
)
def test_my_team_follows_later_node_project_reports(
    app: FastAPI, first: str, first_source: str, later: str, later_source: str
) -> None:
    node, _ = app.state.nodes.claim("build-box")
    teams = app.state.teams
    session_id = f"{node}~worker"
    for project, source in ((first, first_source), (later, later_source)):
        view = session(
            id="worker", name="worker", machine=node, on_host=True, project=project,
            project_auto=source != "set", project_source=source,
        )  # fmt: skip
        app.state.nodes.on_event(node, "sessions", [view.model_dump(mode="json")])
        place_new(teams)
        member = teams.find(session_id)
        assert (member.project, member.project_source, member.checkout) == (project, source, None)
        assert session_id not in teams.repo.load()


def test_renaming_a_hub_project_also_moves_a_node_session_that_reports_it(app: FastAPI, tmp_path: Path) -> None:
    node, _ = app.state.nodes.claim("build-box")
    local = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path)))
    teams = app.state.teams
    teams.set_project(local.id, "acme/shop")
    view = session(
        id="worker", name="worker", machine=node, on_host=True, project="acme/shop",
        project_auto=True, project_source="git remote",
    )  # fmt: skip
    app.state.nodes.on_event(node, "sessions", [view.model_dump(mode="json")])
    session_id = f"{node}~worker"
    assert session_id not in teams.repo.load()

    renamed, count = teams.set_project(local.id, "Storefront", rename=True)

    assert (renamed.project, count) == ("Storefront", 2)
    assert teams.repo.load()[session_id].project == "Storefront"
    assert teams.find(session_id).project == "Storefront"
