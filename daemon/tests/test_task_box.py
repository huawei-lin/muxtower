"""A team task is never typed after text already in its receiver's input box (it would join it, and go as one): it
is held, and the reason is said wherever the task shows (`send_task`, `my_team`, the API), and logged once."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import BoxTaken, Conflict, ConflictCode, InputDisabled, box_taken, input_disabled
from muxtower.sessions.models import CreateSession, UnsentInput
from muxtower.terminal.ports import PaneRef
from muxtower.terminal.typed import Typed
from tests.fakes import FakePane, FakeTmux
from tests.test_submit import box
from tests.test_teams import _tool, delivering, until

BOX = "input box holds text (a draft or a message not sent): it gets the task once the box is empty"


def team(app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path) -> tuple[str, Any, FakePane]:
    make = app.state.sessions.create
    lead = make(CreateSession(runtime="claude", cwd=str(tmp_path), name="lead"))
    worker = make(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker"))
    panes = {p.info.session_name: p for p in tmux.panes.values()}
    token = str(panes[lead.tmux_session].env["MUXTOWER_MCP_TOKEN"])
    _tool(client, token, "set_role", role="lead")
    _tool(client, token, "set_role", role="worker", session_id=worker.id)
    return token, worker, panes[worker.tmux_session]


def typed(pane: FakePane) -> list[str]:
    return [text for kind, text in pane.sent if kind in ("text", "paste")]


def test_a_task_waits_while_the_box_holds_text_and_says_why(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    token, worker, pane = team(app, client, tmux, tmp_path)
    pane.screen = box("/rename slash-no-reply")  # a command whose Enter was lost, still in the box

    queued = _tool(client, token, "send_task", to="worker", text="Add retries to the payment client.")
    assert queued.startswith("Queued for worker")
    with caplog.at_level(logging.INFO, logger="muxtower.teams"):
        for _ in range(3):  # the loop's rounds: held each time, said once
            app.state.team_tasks.deliver()
    assert typed(pane) == []
    assert caplog.text.count("held: input_box") == 1 and "not delivered yet" not in caplog.text

    assert f"held: worker's {BOX}" in _tool(client, token, "my_team")
    [task] = client.get(f"/v1/sessions/{worker.id}/tasks", headers=auth).json()
    assert task["status"] == "held" and task["held_reason"] == "input_box"
    assert task["held_note"] == f"worker's {BOX}"
    latest = client.get("/v1/tasks/latest", params={"to": [worker.id]}, headers=auth).json()
    assert latest[worker.id]["held_note"] == f"worker's {BOX}"

    # The box holds a message typed but not sent (`Session.unsent`): that is said as the cause.
    app.state.terminal.submits._typed[worker.id] = Typed(
        PaneRef(pane.info.socket, pane.info.pane_id), "x", 0, 0.0, unsent=UnsentInput(id="u1", at=datetime.now(UTC))
    )
    note = client.get(f"/v1/sessions/{worker.id}/tasks", headers=auth).json()[0]["held_note"]
    assert note.startswith("worker's input box holds a message typed but not sent") and "box is cleared" in note
    app.state.terminal.submits._typed.clear()

    # Empty again: it goes, and nothing is said of it any more.
    pane.screen = box("")
    app.state.team_tasks.deliver()
    assert typed(pane) == [typed(pane)[0]] and typed(pane)[0].endswith("Add retries to the payment client.")
    [task] = client.get(f"/v1/sessions/{worker.id}/tasks", headers=auth).json()
    assert task["status"] == "delivered" and task["held_reason"] is None and task["held_note"] is None


def test_send_task_answers_why_it_is_held(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> None:
    app = make_app()
    client = TestClient(app)
    token, worker, pane = team(app, client, tmux, tmp_path)
    pane.screen = box("half a draft")
    with delivering(app):
        held = _tool(client, token, "send_task", to="worker", text="And its tests.")
        assert held == f"Held: worker's {BOX} ({worker.id})."
        pane.screen = box("")
        app.state.team_tasks.wake()
        until(lambda: typed(pane))


def test_the_refusal_keeps_its_kind_across_a_nodes_link() -> None:
    from muxtower.nodes.protocol import error_of, status_of

    refused = BoxTaken("the agent's input box already holds text")
    assert isinstance(refused, Conflict) and box_taken(refused)
    again = error_of(status_of(refused), str(refused), refused.response.model_dump(mode="json"))
    assert box_taken(again) and not box_taken(Conflict("a dialog is up"))
    none = InputDisabled()
    over = error_of(status_of(none), str(none), none.response.model_dump(mode="json"))
    assert input_disabled(none) and input_disabled(over) and not box_taken(over) and not input_disabled(refused)
    assert ConflictCode.INPUT_BOX_TAKEN.value == "input_box_taken"


def test_a_send_that_fails_otherwise_no_longer_blames_the_box(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token, worker, pane = team(app, client, tmux, tmp_path)
    pane.screen = box("half a draft")
    _tool(client, token, "send_task", to="worker", text="Add retries to the payment client.")
    app.state.team_tasks.deliver()
    assert client.get(f"/v1/sessions/{worker.id}/tasks", headers=auth).json()[0]["held_reason"] == "input_box"

    pane.screen = box("")

    def down(*_: Any) -> bool:
        raise RuntimeError("tmux went away")

    monkeypatch.setattr(app.state.directory, "send_if_no_dialog", down)
    app.state.team_tasks.deliver()
    [task] = client.get(f"/v1/sessions/{worker.id}/tasks", headers=auth).json()
    assert task["status"] == "held" and task["held_reason"] is None and task["held_note"] is None
    assert "(held)" in _tool(client, token, "my_team")  # no reason given, none known

    monkeypatch.undo()
    app.state.team_tasks.deliver()
    assert client.get(f"/v1/sessions/{worker.id}/tasks", headers=auth).json()[0]["status"] == "delivered"
