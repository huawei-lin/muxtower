"""A team task accepted is delivered, or someone is told it was not: its sender, a session still there, gets a task
back from muxtower; else (a device, a trigger, the Inbox, a session gone) the owner gets a push. A receiver not
listed is waited for a while first (a source catching up after a restart, a node not reported yet)."""

from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.notify.service import notice_key
from muxtower.teams.ports import Task
from muxtower.teams.tasks import MISSING_SECONDS, undelivered_text
from tests.fakes import FakeTmux
from tests.test_task_box import team, typed
from tests.test_teams import _tool


def test_a_task_to_a_session_archived_before_it_went_comes_back_to_its_sender(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path
) -> None:
    token, worker, _ = team(app, client, tmux, tmp_path)
    lead_pane = next(p for p in tmux.panes.values() if p.info.session_name != worker.tmux_session)
    assert _tool(client, token, "send_task", to="worker", text="Add retries to the payment client.").startswith(
        "Queued for worker"
    )
    app.state.archiver.archive(worker.id)
    app.state.team_tasks.deliver()  # the worker's: undeliverable, and a task back to the lead queued
    app.state.team_tasks.deliver()  # the lead's
    [back] = typed(lead_pane)
    assert back.startswith(f"[muxtower event] Your task 1 to {worker.id} was not delivered: worker ({worker.id}) is ")
    assert back.endswith("archived. It said: Add retries to the payment client.")
    assert not back.startswith("[muxtower task from")  # muxtower's, never read as the owner's words


def test_a_device_s_task_not_delivered_is_told_to_the_owner(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path
) -> None:
    _, worker, _ = team(app, client, tmux, tmp_path)
    told: list[tuple[Task, str]] = []
    tasks = app.state.team_tasks
    tasks.undelivered = lambda task, why: told.append((task, why))
    tasks.send(None, "phone", worker.id, "Ship it.", wait=False)
    app.state.archiver.archive(worker.id)
    tasks.deliver()
    [(task, why)] = told
    assert task.status == "undeliverable" and why == f"worker ({worker.id}) is archived"
    title, body = undelivered_text(task, why)
    assert title == f"Task not delivered to {worker.id}"
    assert body == f"worker ({worker.id}) is archived. From phone (a device, not a session): Ship it."
    assert notice_key("undelivered", session_id=worker.id) == f"undelivered:{worker.id}"  # one per receiver


def test_a_receiver_not_listed_is_waited_for_before_its_task_is_undeliverable(app: FastAPI) -> None:
    tasks = app.state.team_tasks
    now = [100.0]
    tasks.clock = lambda: now[0]
    told: list[str] = []
    tasks.undelivered = lambda task, why: told.append(why)
    held = tasks.repo.add(Task(0, datetime.now(UTC), None, "phone (a device, not a session)", "gone1", "x", "held"))
    tasks.deliver()  # not listed (a source not caught up after a restart): it waits
    assert [t.status for t in tasks.repo.held()] == ["held"] and told == []
    now[0] += MISSING_SECONDS
    tasks.deliver()
    assert tasks.repo.held() == [] and told == ["gone1 is gone"]
    assert held.id == 1
