"""Sessions another session starts (MCP start_session) are quieter by default (`notify.agent_started`): its
starter is kept, its finished turns are read as they end and send no "done", and what needs the owner still
alerts. The owner's own sessions, and sessions started already, are not touched. Made-up data only."""

import contextvars
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.mcp.caller import CALLER, Caller
from muxtower.mcp.session_tools import SessionTools, StartArgs
from muxtower.nodes.asked import _team_tool
from muxtower.sessions.models import CreateSession
from tests import screens
from tests.fakes import FakeTmux
from tests.test_inbox_mcp import _rpc, _text, _token_of
from tests.test_marks import marks as _marks
from tests.test_push import SUB, FakeSender


class Hub:
    """A hub with one session working (the starter), a device subscribed to pushes, and the sender."""

    def __init__(self, make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, **settings: Any) -> None:
        self.app = make_app(**settings)
        self.tmux = tmux
        self.tmp_path = tmp_path
        self.client = TestClient(self.app)
        _, token = self.app.state.tokens.create("phone")
        self.auth = {"Authorization": f"Bearer {token}"}
        self.sender = FakeSender()
        self.app.state.push.sender = self.sender
        assert self.client.post("/v1/push/subscriptions", json=SUB, headers=self.auth).status_code == 200
        lead = self.app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="lead"))
        self.lead_id = str(lead.id)
        self.lead = _token_of(tmux, lead.tmux_session)

    def start(self, name: str, **more: Any) -> str:
        """A session the lead starts; its id."""
        arguments = {"runtime": "claude", "cwd": str(self.tmp_path), "name": name, **more}
        answer = _text(
            _rpc(self.client, self.lead, "tools/call", {"name": "start_session", "arguments": arguments}).json()
        )
        assert answer.startswith(f"Started {name} ("), answer
        return answer.split("(", 1)[1].split(")", 1)[0]

    def owners(self, name: str) -> str:
        """A session the owner starts from a device (the app's New session)."""
        made = self.client.post(
            "/v1/sessions", json={"runtime": "claude", "cwd": str(self.tmp_path), "name": name}, headers=self.auth
        )
        assert made.status_code in (200, 201), made.text
        return str(made.json()["id"])

    def view(self, sid: str) -> dict[str, Any]:
        found = self.client.get(f"/v1/sessions/{sid}", headers=self.auth)
        assert found.status_code == 200
        return found.json()  # type: ignore[no-any-return]

    def screen(self, sid: str, screen: str) -> None:
        tmux_session = self.app.state.sessions.get(sid).tmux_session
        next(p for p in self.tmux.panes.values() if p.info.session_name == tmux_session).screen = screen
        self.app.state.monitor.tick()

    def finish(self, sid: str) -> int:
        """A turn ends: the pushes it sends."""
        self.screen(sid, screens.IDLE)
        self.app.state.directory.turn_finished(sid)
        return int(self.app.state.push.notify_done(sid))

    def ask(self, sid: str) -> int:
        """It stops on a permission prompt: the pushes it sends."""
        self.screen(sid, screens.PERMISSION)
        return int(self.app.state.push.notify(sid))


@pytest.fixture
def hub(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> Hub:
    return Hub(make_app, tmp_path, tmux)


def test_a_session_an_agent_starts_is_read_as_its_turns_end_and_alerts_only_when_it_needs_you(hub: Hub) -> None:
    sid = hub.start("helper")
    view = hub.view(sid)
    assert view["notify"] == "needs" and view["auto_read"] is True
    assert hub.app.state.directory.marks.get(sid).started_by == hub.lead_id

    assert hub.finish(sid) == 0  # no "done"
    assert hub.view(sid)["unread"] is False  # and no unread mark
    assert hub.ask(sid) == 1  # an approval: a push
    assert [kind for kind in (s[1] for s in hub.sender.sent) if '"attention"' in kind]


def test_a_session_the_owner_starts_is_as_before(hub: Hub) -> None:
    sid = hub.owners("mine")
    view = hub.view(sid)
    assert view["notify"] == "all" and view["auto_read"] is False
    assert hub.app.state.directory.marks.get(sid).started_by is None
    assert hub.finish(sid) == 1
    assert hub.view(sid)["unread"] is True


@pytest.mark.parametrize(
    ("asked", "notify", "auto_read", "done", "prompt"),
    [("all", "all", False, 1, 1), ("needs", "needs", True, 0, 1), ("off", "off", True, 0, 0)],
)
def test_the_starter_may_ask_for_other_notifications(
    hub: Hub, asked: str, notify: str, auto_read: bool, done: int, prompt: int
) -> None:
    sid = hub.start(f"helper {asked}", notify=asked)
    view = hub.view(sid)
    assert (view["notify"], view["auto_read"]) == (notify, auto_read)
    assert hub.finish(sid) == done
    assert hub.view(sid)["unread"] is (not auto_read)
    assert hub.ask(sid) == prompt


@pytest.mark.parametrize(("setting", "auto_read", "done", "prompt"), [("all", False, 1, 1), ("off", True, 0, 0)])
def test_the_owners_setting_is_honoured(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, setting: str, auto_read: bool, done: int,
    prompt: int,
) -> None:  # fmt: skip
    hub = Hub(make_app, tmp_path, tmux, **{"notify.agent_started": setting})
    sid = hub.start("helper")
    assert (hub.view(sid)["notify"], hub.view(sid)["auto_read"]) == (setting, auto_read)
    assert hub.finish(sid) == done
    assert hub.ask(sid) == prompt


def test_changing_the_setting_leaves_sessions_started_already_as_they_are(hub: Hub) -> None:
    before = hub.start("before")
    changed = hub.client.patch("/v1/settings", json={"values": {"notify.agent_started": "off"}}, headers=hub.auth)
    assert changed.status_code == 200
    assert next(s for s in changed.json()["settings"] if s["key"] == "notify.agent_started")["choice_labels"] == [
        "When it needs me", "Like any session", "Silent",
    ]  # fmt: skip
    after = hub.start("after")
    assert hub.view(before)["notify"] == "needs" and hub.view(after)["notify"] == "off"
    # Changed from its menu since: it keeps what the owner chose.
    assert hub.client.put(f"/v1/sessions/{before}/notify", json={"level": "all"}, headers=hub.auth).status_code == 200
    hub.client.patch("/v1/settings", json={"values": {"notify.agent_started": None}}, headers=hub.auth)
    assert hub.view(before)["notify"] == "all" and hub.view(after)["notify"] == "off"


def test_a_starter_kept_already_is_not_replaced(tmp_path: Path) -> None:
    m = _marks(tmp_path)
    m.started_by_agent("s", "lead", "needs")
    m.set_notify("s", "all")  # the owner, from its menu
    m.started_by_agent("s", "other", "off")
    assert (m.get("s").started_by, m.get("s").notify) == ("lead", "all")
    reloaded = _marks(tmp_path).get("s")
    assert (reloaded.started_by, reloaded.notify, reloaded.auto_read) == ("lead", "all", True)


def test_a_node_sessions_start_through_the_hub_is_kept_on_the_hub(hub: Hub) -> None:
    """A node asks its hub to start every session (`mcp/reach.py`): the hub records the node's session as
    the starter and keeps the marks, as for every node session's."""
    arguments = {"runtime": "claude", "cwd": str(hub.tmp_path), "name": "from the node"}
    params = {"tool": "start_session", "arguments": arguments, "session_id": "s1"}
    # In a context of its own, as the hub runs it (a thread): the caller it sets goes no further.
    answer = contextvars.copy_context().run(_team_tool, hub.app.state.mcp, "build-box", params)
    sid = answer.split("(", 1)[1].split(")", 1)[0]
    assert hub.app.state.directory.marks.get(sid).started_by == "build-box~s1"
    assert hub.view(sid)["notify"] == "needs" and hub.view(sid)["auto_read"] is True


def test_a_session_started_on_a_node_gets_its_marks_on_the_hub(tmp_path: Path) -> None:
    made: list[CreateSession] = []

    def create(request: CreateSession) -> SimpleNamespace:
        made.append(request)
        return SimpleNamespace(id=f"{request.node}~a1", name="web", folder=request.cwd, node=request.node)

    directory = SimpleNamespace(marks=_marks(tmp_path))
    tools = SessionTools(directory, SimpleNamespace(create=create), "hub", lambda: ["build-box"])  # type: ignore[arg-type]
    tools.agent_started = lambda: "needs"
    calling = CALLER.set(Caller("session lead", "lead"))
    try:
        tools.start_session(StartArgs(cwd="/srv", machine="build-box"))
    finally:
        CALLER.reset(calling)  # later tests in this thread call as nobody
    assert made[0].node == "build-box"
    kept = directory.marks.get("build-box~a1")
    assert (kept.started_by, kept.notify, kept.auto_read) == ("lead", "needs", True)
