"""A session that ends on its own where the owner cannot see why is told to the owner (`notify/ended.py`): one
that exits just after the owner declined its prompt (as an agent does when told not to trust its folder), or
while it waited to be trusted. Pushes as its notify level says; never one the owner archived. Made-up data."""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.notify.ended import DECLINED_SECONDS, EndedWatch
from muxtower.notify.text import ended_text
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import PendingAction
from tests import screens
from tests.fakes import FakeTmux
from tests.test_agent_started_notify import Hub
from tests.test_listing import sent as node_session
from tests.test_notify_text import session
from tests.test_trust_dialog import trust_screen


class Ended:
    """What the hub's bus is told under `ended:`."""

    def __init__(self, hub: Hub) -> None:
        self.queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        hub.app.state.bus.subscribe("ended:*", self.queue)

    def told(self) -> list[tuple[str, Any]]:
        out = []
        while not self.queue.empty():
            out.append(self.queue.get_nowait())
        return out


def close(hub: Hub, sid: str) -> None:
    """Its agent exits: its tmux session goes with it."""
    tmux_session = hub.app.state.sessions.get(sid).tmux_session
    for key, pane in list(hub.tmux.panes.items()):
        if pane.info.session_name == tmux_session:
            del hub.tmux.panes[key]
    hub.app.state.monitor.tick()


def pushed(hub: Hub, sid: str) -> list[dict[str, Any]]:
    return [p for _, body in hub.sender.sent if (p := json.loads(body)).get("session_id") == sid]


@pytest.fixture
def hub(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> Hub:
    return Hub(make_app, tmp_path, tmux)


def test_told_no_at_its_trust_prompt_it_exits_and_the_owner_is_told_why(hub: Hub) -> None:
    ended = Ended(hub)
    sid = hub.owners("Plan the launch")
    hub.screen(sid, trust_screen(120))
    assert hub.client.post(f"/v1/sessions/{sid}/deny", headers=hub.auth).status_code == 200
    hub.screen(sid, "Not trusted: exiting.\n$ ")  # what it shows as it goes: no prompt any more
    close(hub, sid)
    assert hub.client.get(f"/v1/sessions/{sid}", headers=hub.auth).status_code == 404  # no longer listed
    [(topic, (title, body))] = ended.told()
    assert topic == f"ended:{sid}" and title == "Plan the launch"
    assert body.startswith("Not started: you didn't trust this folder")
    assert hub.app.state.push.notify_ended(sid, title, body) == 1
    [push] = pushed(hub, sid)
    assert (push["kind"], push["title"]) == ("ended", "Plan the launch")


def test_with_its_pushes_off_nothing_is_pushed(hub: Hub) -> None:
    ended = Ended(hub)
    sid = hub.owners("Plan the launch")
    assert hub.client.put(f"/v1/sessions/{sid}/notify", json={"level": "off"}, headers=hub.auth).status_code == 200
    hub.screen(sid, trust_screen(120))
    hub.client.post(f"/v1/sessions/{sid}/deny", headers=hub.auth)
    close(hub, sid)
    [(_, (title, body))] = ended.told()
    assert hub.app.state.push.notify_ended(sid, title, body) == 0 and pushed(hub, sid) == []


def test_a_session_that_ends_without_a_no_or_a_trust_prompt_is_not_news(hub: Hub) -> None:
    ended = Ended(hub)
    quits = hub.owners("Quits in its terminal")
    hub.screen(quits, screens.IDLE)
    close(hub, quits)
    asks = hub.owners("Asked, not answered here")
    hub.screen(asks, screens.PERMISSION)  # the owner quit it in its terminal while it asked
    close(hub, asks)
    assert ended.told() == []


def test_at_its_trust_prompt_told_no_in_its_own_terminal(hub: Hub) -> None:
    ended = Ended(hub)
    sid = hub.owners("Plan the launch")
    hub.screen(sid, trust_screen(120))
    close(hub, sid)
    [(_, (_, body))] = ended.told()
    assert body.startswith("Not started: its folder was not trusted")


def test_archived_by_the_owner_is_no_news(hub: Hub) -> None:
    sid = hub.owners("Plan the launch")
    hub.screen(sid, trust_screen(120))
    hub.client.post(f"/v1/sessions/{sid}/deny", headers=hub.auth)
    assert hub.client.post(f"/v1/sessions/{sid}/archive", headers=hub.auth).status_code == 204
    assert hub.app.state.push.notify_ended(sid, "Plan the launch", "Not started") == 0


def test_a_decline_long_before_is_not_why_it_ended() -> None:
    told: list[tuple[str, object]] = []
    now = [1000.0]
    watch = EndedWatch(lambda topic, payload: told.append((topic, payload)), clock=lambda: now[0])
    waits = PendingAction(kind="permission", state=AgentState.NEEDS_PERMISSION, tool_name="Bash")
    asked = session(state=AgentState.NEEDS_PERMISSION, pending=waits, needs_attention=True)
    watch.declined(asked)
    now[0] += DECLINED_SECONDS + 1
    watch.vanished(asked.model_copy(update={"state": AgentState.IDLE, "pending": None}))
    assert told == []
    watch.declined(asked)
    now[0] += 5
    watch.vanished(asked.model_copy(update={"state": AgentState.IDLE, "pending": None}))  # as it was declined
    assert told == [(f"ended:{asked.id}", ended_text(asked, declined=True))]
    assert ended_text(asked, declined=True)[1].startswith("Ended after you declined. Approve Bash")


def test_a_nodes_session_that_goes_at_its_trust_prompt_is_told_under_its_id_here(hub: Hub) -> None:
    ended = Ended(hub)
    nodes = hub.app.state.nodes
    node, _ = nodes.claim("build-box")
    waiting = {"state": "needs_trust", "needs_attention": True}
    nodes.on_event(node, "sessions", [{**node_session(), **waiting}, {**node_session(), "id": "s2"}])
    nodes.on_event(node, "sessions", [{**node_session(), "id": "s2"}])  # s1 gone there; s2 stays
    [(topic, (title, body))] = ended.told()
    assert topic == "ended:build-box~s1" and title == "Plan the launch"
    assert body.startswith("Not started: its folder was not trusted")
    assert hub.app.state.push.notify_ended("build-box~s1", title, body) == 1


def test_a_declined_tool_permission_then_a_closed_terminal_is_no_news(hub: Hub) -> None:
    ended = Ended(hub)
    sid = hub.owners("Plan the launch")
    hub.screen(sid, screens.PERMISSION)
    assert hub.client.post(f"/v1/sessions/{sid}/deny", headers=hub.auth).status_code == 200
    close(hub, sid)  # its terminal closed by hand: declining a tool never ends a session
    assert ended.told() == []
