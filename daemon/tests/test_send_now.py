"""Messages waiting in an agent's queue, sent in at once by its own keys (Claude Code: ctrl+x ctrl+s)."""

import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.models import Queue
from muxtower.runtimes.spec import load_runtimes
from tests import screens
from tests.fakes import FakePane, FakeTmux

CHORD = [("key", "C-x"), ("key", "C-s")]


@pytest.mark.parametrize(
    ("screen", "queue"),
    [
        (screens.QUEUED_TOOL, Queue.READY),
        (screens.QUEUED_REPLY, Queue.READY),
        (screens.QUEUED_NARROW, Queue.READY),
        (screens.QUEUED_NOTICE, Queue.READY),
        (screens.QUEUED_TOOL.replace("Press up to edit queued messages", ""), Queue.READY),  # no placeholder
        (screens.QUEUED_DRAFT, Queue.DRAFT),
        (screens.QUEUED_TOOL.replace("Press up to edit queued messages", "\n  more"), Queue.DRAFT),
        (screens.QUEUE_TAKEN, Queue.NONE),
        (screens.QUEUE_QUOTED, Queue.NONE),  # the hint's words, quoted further up
        (screens.BUSY_BOX, Queue.NONE),
        (screens.PERMISSION, Queue.NONE),
    ],
)
def test_a_queued_message_is_told_from_the_screen(screen: str, queue: Queue) -> None:
    assert load_runtimes(None)["claude-code"].queue_of(screen) is queue


def test_an_agent_without_such_keys_has_no_queue_to_send() -> None:
    for name, runtime in load_runtimes(None).items():
        if name != "claude-code":
            assert runtime.config.send_queued is None
            assert runtime.queue_of(screens.QUEUED_TOOL) is Queue.NONE


@pytest.mark.usefixtures("no_collection")
def test_reading_the_queue_stays_fast_on_a_long_screen() -> None:
    claude = load_runtimes(None)["claude-code"]
    started = time.perf_counter()
    claude.queue_of(screens.LONG_IDLE + screens.QUEUED_TOOL.replace("to send now", "to send no"))
    assert time.perf_counter() - started < 0.1


def _pane(app: FastAPI, tmux: FakeTmux, agent: str, screen: str) -> FakePane:
    pane = tmux.add_pane("default", "work", agent)
    pane.screen = screen
    app.state.monitor.tick()
    return pane


def _listed(client: TestClient, auth: dict[str, str]) -> dict[str, object]:
    session: dict[str, object] = client.get("/v1/sessions", headers=auth).json()[0]
    return session


def test_it_is_offered_and_sends_the_keys_only_while_a_message_waits(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    pane = _pane(app, tmux, "claude", screens.QUEUED_TOOL)
    session = _listed(client, auth)
    assert session["queue"] == "ready"
    url = f"/v1/sessions/{session['id']}/send-now"
    assert client.post(url, headers=auth).status_code == 204
    assert pane.sent == CHORD

    # Read again before the keys: what the list last saw may be a moment old.
    pane.sent.clear()
    for screen, why in ((screens.QUEUE_TAKEN, "no message is queued"), (screens.QUEUED_DRAFT, "text is typed")):
        pane.screen = screen
        refused = client.post(url, headers=auth)
        assert refused.status_code == 409
        assert why in refused.text
    assert pane.sent == []
    app.state.monitor.tick()
    assert _listed(client, auth)["queue"] == "draft"  # waiting still, its input box not empty


def test_nothing_is_sent_to_one_that_is_not_working(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    pane = _pane(app, tmux, "claude", screens.IDLE_BOX)
    session = _listed(client, auth)
    assert session["queue"] == "none"
    pane.screen = screens.QUEUED_TOOL  # even were its screen to show the hint since
    refused = client.post(f"/v1/sessions/{session['id']}/send-now", headers=auth)
    assert refused.status_code == 409
    assert "not working" in refused.text
    assert pane.sent == []


def test_another_agent_is_refused(app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux) -> None:
    pane = _pane(app, tmux, "codex", screens.CODEX_WORKING)
    session = _listed(client, auth)
    assert session["queue"] == "none"
    assert client.post(f"/v1/sessions/{session['id']}/send-now", headers=auth).status_code == 409
    assert pane.sent == []
