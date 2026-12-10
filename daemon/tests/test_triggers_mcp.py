"""An agent's own triggers over MCP: create_trigger (pending, for itself or a session of its project, no secret
told), list_triggers and change_trigger on its own only; another session's triggers and the owner's are
invisible and untouchable; approving is never an MCP tool. Made-up data only."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.mcp.caller import CALLER, Caller
from muxtower.nodes import protocol
from muxtower.sessions.models import CreateSession, Session
from muxtower.triggers.models import DeliverAction
from muxtower.triggers.tools import NoArgs, TriggerTools
from tests.fakes import FakeTmux
from tests.test_inbox_mcp import _rpc, _text, _token_of


def _tool(client: TestClient, token: str, tool: str, arguments: dict[str, Any]) -> Any:
    return _rpc(client, token, "tools/call", {"name": tool, "arguments": arguments}).json()


class Team:
    def __init__(self, app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
        self.app, self.client = app, TestClient(app)
        self.asked: list[tuple[str, str, str]] = []
        app.state.push.notify_trigger_approval = lambda name, title, body: self.asked.append((name, title, body)) or 1
        self.watcher = self.session(tmux, tmp_path, "release-watch", "release", "acme/web")
        self.planner = self.session(tmux, tmp_path, "planner", "planner", "acme/web")
        self.other = self.session(tmux, tmp_path, "elsewhere", "release", "acme/shop")
        _, self.device = app.state.tokens.create("phone")
        self.auth = {"Authorization": f"Bearer {self.device}"}

    def session(self, tmux: FakeTmux, tmp_path: Path, name: str, role: str, project: str) -> tuple[Session, str]:
        session = self.app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name=name))
        self.app.state.teams.set_role(session.id, role, None)
        self.app.state.teams.set_project(session.id, project)
        return session, _token_of(tmux, session.tmux_session)

    def call(self, who: tuple[Session, str], tool: str, **arguments: Any) -> tuple[str, bool]:
        reply = _tool(self.client, who[1], tool, arguments)
        return _text(reply), bool(reply["result"]["isError"])


@pytest.fixture
def team(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Team:
    return Team(app, tmux, tmp_path)


INSTRUCTION = "Read the acme/web release notes and say what breaks for us."


def test_create_makes_a_pending_trigger_for_the_caller_and_tells_no_secret(team: Team) -> None:
    text, error = team.call(team.watcher, "create_trigger", name="acme-web-releases", instruction=INSTRUCTION)
    assert not error
    assert "muxtower trigger acme-web-releases --data -" in text and "approv" in text
    assert "secret" not in text.lower() and "/fire" not in text
    trigger = team.app.state.triggers.by_name("acme-web-releases")
    me = team.watcher[0].id
    assert trigger.origin.kind == "agent" and trigger.origin.session_id == me
    assert trigger.approval.state == "pending" and trigger.instruction == INSTRUCTION
    assert isinstance(trigger.action, DeliverAction) and trigger.action.to == me
    assert trigger.dedupe is not None and trigger.dedupe.field == "id"
    assert team.asked == [("acme-web-releases", "Approve trigger acme-web-releases?", f"release-watch: {INSTRUCTION}")]
    with team.app.state.audit.db.connect() as conn:
        rows = conn.execute("SELECT actor, action, session_id, detail FROM audit_log WHERE action = 'trigger_create'")
        assert [tuple(r) for r in rows] == [
            (f"session {me}", "trigger_create", trigger.id, "acme-web-releases (agent, pending)")
        ]
    fired = team.client.post("/v1/triggers/fire-by-name", headers=team.auth, json={"name": "acme-web-releases"})
    assert fired.json()["outcome"] == "not_approved"


def test_to_a_teammate_of_its_project_never_another_project(team: Team) -> None:
    _, error = team.call(team.watcher, "create_trigger", name="for-planner", instruction="Plan the launch",
                         to="planner")  # fmt: skip
    assert not error
    action = team.app.state.triggers.by_name("for-planner").action
    assert isinstance(action, DeliverAction) and action.to == "planner@acme/web"
    _, error = team.call(team.watcher, "create_trigger", name="by-id", instruction="x", to=team.planner[0].id)
    assert not error and team.app.state.triggers.by_name("by-id").action.to == team.planner[0].id
    text, error = team.call(team.watcher, "create_trigger", name="away", instruction="x", to="release@acme/shop")
    assert error and "not your project" in text
    text, error = team.call(team.watcher, "create_trigger", name="away2", instruction="x", to=team.other[0].id)
    assert error and "not your project" in text
    assert [t.name for t in team.app.state.triggers.all()] == ["by-id", "for-planner"]


def test_list_shows_only_the_callers_own(team: Team) -> None:
    team.call(team.watcher, "create_trigger", name="acme-web-releases", instruction=INSTRUCTION)
    team.call(team.other, "create_trigger", name="shop-orders", instruction="Their private plan")
    owners = {"name": "owners", "instruction": "The owner's own", "action": {"kind": "notify"}}
    made = team.client.post("/v1/triggers", headers=team.auth, json=owners)
    assert made.status_code == 201
    text, error = team.call(team.watcher, "list_triggers")
    assert not error
    assert text.startswith("acme-web-releases · waiting for approval · on · to ") and "never fired" in text
    for hidden in ("shop-orders", "Their private plan", "owners", "The owner's own", "secret"):
        assert hidden not in text
    assert team.call(team.planner, "list_triggers")[0] == "You have no triggers."


def test_change_pauses_resumes_and_deletes_only_its_own(team: Team) -> None:
    team.call(team.watcher, "create_trigger", name="acme-web-releases", instruction=INSTRUCTION)
    store = team.app.state.triggers
    tid = store.by_name("acme-web-releases").id
    team.client.post(f"/v1/triggers/{tid}/approve", headers=team.auth)
    for intruder in (team.planner, team.other):
        for action in ("pause", "delete"):
            text, error = team.call(intruder, "change_trigger", name="acme-web-releases", action=action)
            assert error and "no trigger named" in text
    assert store.get(tid).enabled and store.get(tid).approval.state == "approved"
    assert team.call(team.watcher, "change_trigger", name="acme-web-releases", action="pause") == (
        "Trigger acme-web-releases paused.", False)  # fmt: skip
    assert not store.get(tid).enabled and store.get(tid).approval.state == "approved"
    team.call(team.watcher, "change_trigger", name="acme-web-releases", action="resume")
    assert store.get(tid).enabled
    team.call(team.watcher, "change_trigger", name="acme-web-releases", action="delete")
    assert store.all() == []


def test_the_owners_trigger_cannot_be_touched_by_an_agent(team: Team) -> None:
    team.client.post("/v1/triggers", headers=team.auth, json={"name": "owners", "action": {"kind": "notify"}})
    text, error = team.call(team.watcher, "change_trigger", name="owners", action="delete")
    assert error and "no trigger named" in text and len(team.app.state.triggers.all()) == 1


def test_a_device_is_no_session_and_approving_is_no_tool(team: Team) -> None:
    reply = _tool(team.client, team.device, "create_trigger", {"name": "from-device", "instruction": "x"})
    assert reply["result"]["isError"] and "only a session" in _text(reply)
    tools = {t["name"] for t in _rpc(team.client, team.watcher[1], "tools/list").json()["result"]["tools"]}
    assert {"create_trigger", "list_triggers", "change_trigger"} <= tools
    assert not any("trigger" in t and t not in protocol.TRIGGER_TOOLS for t in tools)


def test_on_a_node_the_hub_answers(make_app: Callable[..., FastAPI]) -> None:
    asked: list[tuple[str, dict[str, Any], str | None]] = []

    def forward(name: str, args: dict[str, Any], session: str | None) -> str:
        asked.append((name, args, session))
        return "from the hub"

    app = make_app()
    tools = {t.name: t for t in TriggerTools(app.state.triggers, app.state.team_tasks, app.state.audit,
                                              lambda *_: None, forward).tools()}  # fmt: skip
    CALLER.set(Caller("session s1", "s1"))
    assert tools["list_triggers"].run(NoArgs()) == "from the hub"
    assert asked == [("list_triggers", {}, "s1")] and app.state.triggers.all() == []
    assert set(tools) == protocol.TRIGGER_TOOLS
