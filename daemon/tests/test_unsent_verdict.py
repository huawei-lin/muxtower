"""A message whose Enter is not taken (it stays in the input box: `Session.unsent`) is no message delivered: an
agent's send_message gets an error, and a team task is not counted delivered but told as not delivered (never typed
again: once the owner sends it from the box, a second copy would go too). The sender waits for the verdict only
while the capture loop runs; here the test drives its ticks."""

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict
from muxtower.mcp.service import MessageArgs
from muxtower.teams.ports import Task
from tests.fakes import FakePane, FakeTmux
from tests.test_submit import Clock, after, box, launch
from tests.test_teams import until


@pytest.fixture
def clock(app: FastAPI) -> Clock:
    """The submit checks' clock, moved by the test; a verdict waited for, as while the capture loop runs."""
    fake = Clock()
    app.state.terminal.submits.clock = fake
    app.state.terminal.submits.verdicts = lambda: True
    return fake


def _in_thread(run: Callable[[], Any]) -> tuple[threading.Thread, dict[str, Any]]:
    out: dict[str, Any] = {}

    def go() -> None:
        try:
            out["value"] = run()
        except Exception as exc:  # noqa: BLE001 - looked at by the test
            out["error"] = exc

    thread = threading.Thread(target=go)
    thread.start()
    return thread, out


def _stays_in_the_box(app: FastAPI, clock: Clock, pane: FakePane, *lines: str) -> None:
    until(lambda: ("key", "Enter") in pane.sent)
    pane.screen = box(*lines)  # its Enter was taken for a new line: the box still holds it
    after(app, clock, 2.0)  # its Enter pressed once more
    after(app, clock, 2.5)  # and again
    after(app, clock, 4.5)  # still there: typed but not sent


def test_send_message_says_its_enter_was_not_taken(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    thread, out = _in_thread(lambda: app.state.mcp.send_message(MessageArgs(session_id=sid, text="hi")))
    _stays_in_the_box(app, clock, pane, "[muxtower message from unknown (a device, not a session)]", "hi")
    thread.join(10)
    assert isinstance(out.get("error"), Conflict)
    assert "its Enter was not taken: the message waits there unsent" in str(out["error"])


def test_a_task_whose_enter_was_not_taken_is_told_not_delivered(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    tasks = app.state.team_tasks
    told: list[tuple[Task, str]] = []
    tasks.undelivered = lambda task, why: told.append((task, why))
    tasks.send(None, "phone", sid, "Fix it.", wait=False)
    thread, _ = _in_thread(tasks.deliver)
    _stays_in_the_box(app, clock, pane, "[muxtower task from phone (a device, not a session)] Fix it.")
    thread.join(10)
    [(task, why)] = told
    assert task.status == "undeliverable" and "its Enter was not taken: it waits there unsent" in why
    assert pane.sent.count(("text", "[muxtower task from phone (a device, not a session)] Fix it.")) == 1


def test_a_message_that_went_is_said_typed(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    thread, out = _in_thread(lambda: app.state.mcp.send_message(MessageArgs(session_id=sid, text="hi")))
    until(lambda: ("key", "Enter") in pane.sent)
    pane.screen = box("")  # sent: the box is empty again
    after(app, clock, 2.0)
    thread.join(10)
    assert out.get("value", "").startswith("Typed into")


def test_each_sender_gets_the_verdict_on_its_own_message(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    submits = app.state.terminal.submits
    record = app.state.sessions.repo.get(sid)
    runtime = app.state.sessions.runtime_of(record)
    first_typed, second_typed, first_asks = threading.Event(), threading.Event(), threading.Event()

    def first() -> bool | None:
        submits.expect(sid, record.pane, runtime, "one", 0, [])
        submits.pressed(sid)
        first_typed.set()
        first_asks.wait(5)  # it asks only once the second message was typed into the same pane
        return submits.outcome(sid, 0, 5)  # type: ignore[no-any-return]

    def second() -> bool | None:
        submits.expect(sid, record.pane, runtime, "two", 0, [])
        submits.pressed(sid)
        second_typed.set()
        return submits.outcome(sid, 0, 5)  # type: ignore[no-any-return]

    a, said_a = _in_thread(first)
    first_typed.wait(5)
    submits.submitted(sid)  # its agent's hook: the first went
    b, said_b = _in_thread(second)
    second_typed.wait(5)
    first_asks.set()
    a.join(5)
    pane.screen = box("two")  # the second stays in the box
    for seconds in (2.0, 2.5, 4.5):
        after(app, clock, seconds)
    b.join(5)
    assert (said_a.get("value"), said_b.get("value")) == (True, False)


def test_a_session_whose_task_stays_unsent_is_told_not_to_send_it_again(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    from muxtower.sessions.models import CreateSession

    sid, pane = launch(client, auth, tmux, tmp_path)
    lead = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="lead"))
    lead_pane = next(p for p in tmux.panes.values() if p.info.session_name == lead.tmux_session)
    lead_pane.screen = box("")
    tasks = app.state.team_tasks
    tasks.send(lead.id, "lead", sid, "Fix it.", wait=False)
    thread, _ = _in_thread(tasks.deliver)
    _stays_in_the_box(app, clock, pane, f"[muxtower task from lead (no role) · {lead.id}] Fix it.")
    thread.join(10)
    app.state.terminal.submits.verdicts = lambda: False  # the bounce's own verdict is not this test's
    tasks.deliver()
    [back] = [text for kind, text in lead_pane.sent if kind in ("text", "paste")]
    assert "It said: Fix it. Do not send it again: muxtower presses Enter on it again before the next message" in back
