import hashlib
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict
from muxtower.hooks.events import HookEvent
from tests import screens
from tests.fakes import FakePane, FakeTmux


def _adopt(app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux) -> tuple[str, FakePane]:
    pane = tmux.add_pane("default", "work", "claude")
    app.state.monitor.tick()
    return client.get("/v1/sessions", headers=auth).json()[0]["id"], pane


def test_approve_prefers_session_wide_option(app: FastAPI, client: TestClient, auth: dict[str, str],
                                             tmux: FakeTmux) -> None:  # fmt: skip
    sid, pane = _adopt(app, client, auth, tmux)
    pane.screen = screens.PERMISSION
    res = client.post(f"/v1/sessions/{sid}/approve", json={}, headers=auth)
    assert res.status_code == 200 and res.json()["option"] == "2"
    assert pane.sent == [("key", "Down"), ("key", "Enter")]


def test_explicit_option_and_deny(app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux) -> None:
    sid, pane = _adopt(app, client, auth, tmux)
    pane.screen = screens.QUESTION
    assert client.post(f"/v1/sessions/{sid}/approve", json={"option": "9"}, headers=auth).status_code == 400
    assert client.post(f"/v1/sessions/{sid}/approve", json={}, headers=auth).status_code == 409  # a human decides
    assert client.post(f"/v1/sessions/{sid}/approve", json={"option": "2"}, headers=auth).json()["option"] == "2"
    assert pane.sent == [("key", "Down"), ("key", "Enter")]
    assert client.post(f"/v1/sessions/{sid}/deny", headers=auth).status_code == 200
    assert pane.sent[-1] == ("key", "Escape")


def test_refuses_when_nothing_is_on_screen(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    sid, pane = _adopt(app, client, auth, tmux)
    pane.screen = screens.BUSY
    assert client.post(f"/v1/sessions/{sid}/approve", json={}, headers=auth).status_code == 409
    assert pane.sent == []


def test_hook_only_dialog_waits_until_settled(app: FastAPI, tmux: FakeTmux) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    app.state.monitor.tick()
    record = app.state.sessions.repo.list()[0]
    record.hook_token_hash = hashlib.sha256(b"t").hexdigest()
    with app.state.sessions.repo.db.connect() as conn:
        conn.execute("UPDATE sessions SET hook_token_hash = ? WHERE id = ?", (record.hook_token_hash, record.id))
    app.state.sessions.apply_hook(record.id, "t", HookEvent(hook_event_name="PermissionRequest", tool_name="Bash"))
    pane.screen = "a custom theme no rule recognises\n ❯ Yes\n   No\n"

    approvals = app.state.approvals
    with pytest.raises(Conflict, match="not on screen"):
        approvals.approve(record.id, None)
    app.state.sessions.live[record.id].hook.at = time.monotonic() - 2
    assert approvals.approve(record.id, None).option == "1"  # settled, rules miss, menu readable -> allowed
    with pytest.raises(Conflict, match="not on screen"):
        approvals.approve(record.id, None, strict=True)  # auto-approve never acts on hooks alone


def test_pending_marks_the_recommended_option(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    sid, pane = _adopt(app, client, auth, tmux)
    pane.screen = screens.PERMISSION
    app.state.monitor.tick()
    pending = client.get(f"/v1/sessions/{sid}", headers=auth).json()["pending"]
    assert pending["recommended"] == "2"


def test_back_to_back_permission_dialogs_refresh_after_busy_hook(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    sid, pane = _adopt(app, client, auth, tmux)
    record = app.state.sessions.repo.list()[0]
    record.hook_token_hash = hashlib.sha256(b"t").hexdigest()
    with app.state.sessions.repo.db.connect() as conn:
        conn.execute("UPDATE sessions SET hook_token_hash = ? WHERE id = ?", (record.hook_token_hash, record.id))

    pane.screen = screens.PERMISSION
    assert sid in app.state.monitor.tick().attention

    # A BUSY hook arrives after the first prompt is approved; unchanged screen stays BUSY.
    app.state.sessions.apply_hook(record.id, "t", HookEvent(hook_event_name="PostToolUse", tool_name="Bash"))
    app.state.monitor.tick()
    assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["state"] == "busy"

    # A second distinct permission dialog appears without an intermediate idle/busy tick: it must surface.
    pane.screen = screens.PERMISSION.replace("rm -rf build/", "rm -rf dist/")
    assert sid in app.state.monitor.tick().attention
    assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["state"] == "needs_permission"


@pytest.mark.parametrize("screen", [screens.UNKNOWN_DIALOG_STATUS, screens.OLD_LIST_ABOVE_UNKNOWN_DIALOG])
def test_a_dialog_whose_choices_cannot_be_read_is_never_answered_for_the_owner(
    app: FastAPI, tmux: FakeTmux, screen: str
) -> None:
    """Told by its interaction area alone, with no choices read: even a runtime that auto-approves its state has
    nothing to pick, so approve refuses (409) and nothing is typed. An older list above it gives it none."""
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screen
    app.state.monitor.tick()
    record = app.state.sessions.repo.list()[0]
    effective = app.state.sessions.effective(record)
    assert effective.state.value == "needs_answer" and effective.pending.options == []
    for option in (None, "1"):  # nothing approves, nor picks a choice the owner named
        with pytest.raises(Conflict, match="cannot read the choices"):
            app.state.approvals.approve(record.id, option, strict=True)
    assert pane.sent == []
