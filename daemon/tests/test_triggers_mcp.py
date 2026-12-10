"""An agent's own triggers over MCP: create_trigger (pending, for itself or a session of its project, no secret
told), list_triggers and change_trigger on its own only; another session's triggers and the owner's are
invisible and untouchable; approving is never an MCP tool. Made-up data only."""

import contextvars
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Invalid
from muxtower.mcp.caller import CALLER, Caller
from muxtower.nodes import protocol
from muxtower.nodes.asked import _team_tool
from muxtower.sessions.models import CreateSession, Session
from muxtower.triggers.models import DeliverAction
from muxtower.triggers.tools import NoArgs, TriggerTools, _aimed
from tests.fakes import FakeTmux
from tests.test_inbox_mcp import _rpc, _text, _token_of
from tests.test_nodes import report
from tests.test_triggers_approval import approve


def _tool(client: TestClient, token: str, tool: str, arguments: dict[str, Any]) -> Any:
    return _rpc(client, token, "tools/call", {"name": tool, "arguments": arguments}).json()


class Team:
    def __init__(self, app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
        self.app, self.client = app, TestClient(app)
        self.asked: list[tuple[str, str, str, str | None]] = []
        app.state.push.notify_trigger_approval = (
            lambda name, title, body, session_id=None: self.asked.append((name, title, body, session_id)) or 1
        )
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
    assert trigger.dedupe is not None and trigger.dedupe.field == "id" and trigger.rate_per_hour == 60
    assert team.asked == [
        ("acme-web-releases", "Approve trigger acme-web-releases?", f"release-watch: {INSTRUCTION}", team.watcher[0].id)
    ]  # a tap opens the session that made it, where it is approved
    with team.app.state.audit.db.connect() as conn:
        rows = conn.execute("SELECT actor, action, session_id, detail FROM audit_log WHERE action = 'trigger_create'")
        assert [tuple(r) for r in rows] == [
            (f"session {me}", "trigger_create", trigger.id, "acme-web-releases (agent, pending)")
        ]
    fired = team.client.post("/v1/triggers/fire-by-name", headers=team.auth, json={"name": "acme-web-releases"})
    assert fired.json()["outcome"] == "not_approved"


def test_it_reaches_only_its_maker_and_the_owner_may_aim_it_elsewhere(team: Team) -> None:
    """An agent's trigger is for events from outside, never to hand work to a teammate (send_task does that): it
    names no target. The owner may aim it at another before approving it, and it goes there."""
    listed = _rpc(team.client, team.watcher[1], "tools/list").json()["result"]["tools"]
    tools = {t["name"]: t for t in listed}
    created = tools["create_trigger"]
    assert "to" not in created["inputSchema"]["properties"]
    assert "For outside events only; to hand work to a teammate, use send_task." in created["description"]
    for to in ("planner", team.planner[0].id, team.watcher[0].id):  # as a node from before may still send it
        args = {"name": "for-planner", "instruction": "x", "to": to}
        refused = _rpc(team.client, team.watcher[1], "tools/call", {"name": "create_trigger", "arguments": args})
        assert "delivers only to you: to hand work to a teammate, use send_task" in refused.json()["error"]["message"]
    assert not team.call(team.watcher, "create_trigger", name="acme-web-releases", instruction=INSTRUCTION, to=None)[1]
    store = team.app.state.triggers
    tid = store.by_name("acme-web-releases").id
    assert store.get(tid).action.to == team.watcher[0].id
    patch = {"action": {"kind": "deliver", "to": "planner@acme/web"}, "clear_dedupe": False, "clear_rate": False}
    assert team.client.patch(f"/v1/triggers/{tid}", headers=team.auth, json=patch).status_code == 200
    assert store.get(tid).approval.state == "pending"  # the owner's edit approves nothing by itself
    approve(team.client, team.auth, tid)
    fired = team.client.post(
        "/v1/triggers/fire-by-name", headers=team.auth, json={"name": "acme-web-releases", "payload": {"id": "v2"}}
    ).json()
    assert (fired["outcome"], fired["target"]) == ("delivered", team.planner[0].id)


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
    approve(team.client, team.auth, tid)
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


def test_at_most_three_wait_for_the_owner_per_session(team: Team) -> None:
    for n in range(3):
        assert not team.call(team.watcher, "create_trigger", name=f"watch-{n}", instruction="x")[1]
    text, error = team.call(team.watcher, "create_trigger", name="watch-3", instruction="x")
    assert error and text == "3 triggers are waiting for the owner's approval; wait or change_trigger delete one"
    assert not team.call(team.planner, "create_trigger", name="planners", instruction="x")[1]  # its own count
    approve(team.client, team.auth, team.app.state.triggers.by_name("watch-0").id)
    assert not team.call(team.watcher, "create_trigger", name="watch-3", instruction="x")[1]


def test_a_session_in_no_project_may_aim_only_at_itself(team: Team, tmp_path: Path) -> None:
    """Kept for a target an agent may be given again: two sessions in no project, in folders of one name on two
    machines, are no team, and one in a project cannot reach one in none."""
    made = []
    for folder, name in ((tmp_path / "a" / "work", "lone"), (tmp_path / "b" / "work", "other-work")):
        folder.mkdir(parents=True)
        made.append(team.app.state.sessions.create(CreateSession(runtime="claude", cwd=str(folder), name=name)))
    members = {m.session.id: m for m in team.app.state.teams.members()}
    lone, other, watcher, planner = (members[s.id] for s in (*made, team.watcher[0], team.planner[0]))
    assert lone.project == other.project == "work" and lone.project_source == "folder"  # only their folders' name
    _aimed(lone, lone)
    for target in (other, watcher):
        with pytest.raises(Invalid, match="you are in no project"):
            _aimed(lone, target)
    with pytest.raises(Invalid, match="no project"):
        _aimed(watcher, lone)
    with pytest.raises(Invalid, match="not your project"):
        _aimed(watcher, members[team.other[0].id])
    _aimed(watcher, planner)


def test_a_node_sessions_trigger_marks_the_session_the_hub_lists(
    make_app: Callable[..., FastAPI], tmp_path: Path
) -> None:
    """A node's agent makes a trigger through its hub (`nodes/asked.py`): the trigger's maker is the session as the
    hub lists it (`node~id`), so that listed session carries the approval it waits for, and needs the owner."""
    app = make_app()
    node, _ = app.state.nodes.claim("build-box")
    app.state.nodes.on_event(node, "sessions", [report(id="s1", on_host=True, cwd=str(tmp_path), name="watcher")])
    listed = f"{node}~s1"
    arguments = {"name": "acme-web-releases", "instruction": INSTRUCTION, "to": None}  # `to`: as a node sends it
    params = {"tool": "create_trigger", "arguments": arguments, "session_id": "s1"}
    answer = contextvars.copy_context().run(_team_tool, app.state.mcp, node, params)  # as the hub runs it
    assert "Trigger acme-web-releases made for you" in answer
    trigger = app.state.triggers.by_name("acme-web-releases")
    assert trigger.origin.session_id == listed and trigger.action.to == listed
    view = app.state.directory.get(listed)
    assert [a.name for a in view.trigger_approvals] == ["acme-web-releases"]
    assert view.needs_you and not view.needs_attention


def test_teammates_see_that_a_trigger_waits_for_the_owner_beside_its_state(team: Team) -> None:
    """my_team and list_sessions say the owner is needed, and that it is only a trigger to approve: the agent is
    not stopped on a prompt, so a teammate may still write to it."""
    mark = "NEEDS THE OWNER (a trigger to approve)"
    assert mark not in team.call(team.planner, "my_team")[0]
    team.call(team.watcher, "create_trigger", name="acme-web-releases", instruction=INSTRUCTION)
    line = next(ln for ln in team.call(team.planner, "my_team")[0].splitlines() if team.watcher[0].id in ln)
    assert mark in line
    listed = team.call(team.planner, "list_sessions")[0]
    assert mark in next(ln for ln in listed.splitlines() if team.watcher[0].id in ln)
    approve(team.client, team.auth, team.app.state.triggers.by_name("acme-web-releases").id)
    assert "NEEDS THE OWNER" not in team.call(team.planner, "my_team")[0]


def test_a_session_archived_on_its_node_settles_what_waits_once_the_hub_lists_it(
    make_app: Callable[..., FastAPI], tmp_path: Path
) -> None:
    """Archived on its node's own daemon (never through the hub's Archiver): once the hub lists it archived, the
    triggers its agent made that still wait are rejected, once."""
    app = make_app()
    node, _ = app.state.nodes.claim("build-box")
    live = report(id="s1", on_host=True, cwd=str(tmp_path), name="watcher")
    app.state.nodes.on_event(node, "sessions", [live])
    params = {"tool": "create_trigger", "arguments": {"name": "acme-web-releases", "instruction": INSTRUCTION},
              "session_id": "s1"}  # fmt: skip
    contextvars.copy_context().run(_team_tool, app.state.mcp, node, params)
    store = app.state.triggers
    app.state.directory.list()
    assert store.by_name("acme-web-releases").approval.state == "pending"  # listed live: it still asks
    app.state.nodes.on_event(node, "sessions", [{**live, "archived_at": "2026-12-01T10:00:00Z"}])
    for _ in range(2):  # listed again and again (every change lists): settled once
        app.state.directory.list()
        app.state.directory._listed = (float("-inf"), [])  # the next list is a new one
    trigger = store.by_name("acme-web-releases")
    assert (trigger.approval.state, trigger.approval.by) == ("rejected", "archived")
    with app.state.audit.db.connect() as conn:
        rows = conn.execute("SELECT actor, detail FROM audit_log WHERE action = 'trigger_reject'").fetchall()
    assert [tuple(r) for r in rows] == [("archive", "acme-web-releases (its session was archived)")]
