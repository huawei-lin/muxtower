"""The owner's held messages are kept in the database: a restart loses none and keeps their order; each row goes once
its message is sent or let go; archiving a session with some waiting tells the owner how many were not sent."""

import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.infra.db import Database
from muxtower.sessions.held import HeldInput, HeldState
from muxtower.sessions.held_repository import SqliteHeldInputs
from muxtower.sessions.models import UnsentInput
from muxtower.terminal.models import ImageInput, SendInput
from tests import screens
from tests.fakes import FakeTmux


def _client(app: FastAPI) -> tuple[TestClient, dict[str, str]]:
    _, token = app.state.tokens.create(f"phone-{uuid4().hex[:6]}")
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def _kept(app: FastAPI) -> dict[str, HeldState]:
    store = app.state.directory.held_store
    assert store is not None
    return store.load()  # type: ignore[no-any-return]


def _held_on_a_dialog(app: FastAPI, tmux: FakeTmux, *messages: str) -> str:
    client, auth = _client(app)
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.PERMISSION
    app.state.monitor.tick()
    sid: str = client.get("/v1/sessions", headers=auth).json()[0]["id"]
    for text in messages:
        sent = client.post(f"/v1/sessions/{sid}/input", headers=auth, json={"text": text, "enter": True})
        assert sent.status_code == 202
    return sid


def test_held_messages_survive_a_restart_in_order_and_go_once_sent(
    make_app: Callable[..., FastAPI], tmux: FakeTmux
) -> None:
    sid = _held_on_a_dialog(make_app(), tmux, "first", "second")

    again = make_app()  # the daemon restarted; the pane ran on
    client, auth = _client(again)
    shown = client.get(f"/v1/sessions/{sid}", headers=auth).json()["held_inputs"]
    assert [item["delivery"] for item in shown] == ["auto", "auto"]
    [pane] = tmux.panes.values()
    pane.screen = screens.IDLE
    again.state.monitor.tick()
    assert pane.sent == [("text", "first"), ("key", "Enter"), ("text", "second"), ("key", "Enter")]
    assert _kept(again) == {}


def test_a_held_message_the_owner_lets_go_is_no_longer_kept(make_app: Callable[..., FastAPI], tmux: FakeTmux) -> None:
    app = make_app()
    sid = _held_on_a_dialog(app, tmux, "let go", "keep")
    client, auth = _client(app)
    let_go, keep = (item["id"] for item in client.get(f"/v1/sessions/{sid}", headers=auth).json()["held_inputs"])
    assert client.delete(f"/v1/sessions/{sid}/held-inputs/{let_go}", headers=auth).status_code == 204
    [(key, item)] = _kept(app)[sid].items
    assert key == keep and item.body.text == "keep"


def test_archiving_with_held_messages_says_how_many_were_not_sent(
    make_app: Callable[..., FastAPI], tmux: FakeTmux
) -> None:
    app = make_app()
    sid = _held_on_a_dialog(app, tmux, "one", "two")
    client, auth = _client(app)
    assert client.post(f"/v1/sessions/{sid}/archive", headers=auth).status_code in (200, 204)
    shown = client.get(f"/v1/sessions/{sid}", headers=auth).json()
    assert shown["archived_at"] and shown["held_inputs"] == [] and shown["held_not_sent"] == 2
    assert _kept(app) == {}  # the texts go with the session: only the count is kept


def test_an_interrupted_session_keeps_its_held_messages_for_the_owner(
    make_app: Callable[..., FastAPI], tmux: FakeTmux
) -> None:
    app = make_app()
    sid = _held_on_a_dialog(app, tmux, "after the dialog")
    record = app.state.directory.local.repo.get(sid)
    record.interrupted_at = datetime.now(UTC)
    app.state.directory.local.repo.upsert(record)
    app.state.directory.input_ended(sid)
    [(_, item)] = _kept(app)[sid].items
    assert item.body.text == "after the dialog" and not item.deliver_after  # never sent by itself into a new run


def test_the_store_keeps_every_part_of_a_sessions_held_input(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    db.migrate()
    store = SqliteHeldInputs(db)
    image = ImageInput(media_type="image/png", data="aGVsbG8=")
    state = HeldState(
        items=[
            ("b", HeldInput(SendInput(text="second", enter=True, images=[image]), True)),
            ("a", HeldInput(SendInput(text="first"), False)),
        ],
        login=True,
        login_notice="notice",
        unsent=(UnsentInput(id="u", at=datetime(2026, 1, 2, tzinfo=UTC)), SendInput(text="again", enter=True)),
    )
    store.save("s1", state)
    store.save("s2", HeldState(items=[("c", HeldInput(SendInput(text="other"), True))]))
    assert store.load() == {"s1": state, "s2": HeldState(items=[("c", HeldInput(SendInput(text="other"), True))])}
    store.save("s1", HeldState())
    assert list(store.load()) == ["s2"]


class _SpyStore:
    """Keeps nothing; counts each write, and can hold one session's write until told to go on."""

    def __init__(self) -> None:
        self.saved: list[str] = []
        self.slow: str | None = None
        self.go_on = threading.Event()
        self.started = threading.Event()

    def load(self) -> dict[str, HeldState]:
        return {}

    def save(self, session_id: str, state: HeldState) -> None:
        if session_id == self.slow:
            self.started.set()
            assert self.go_on.wait(5)
        self.saved.append(session_id)


def _hold(directory: object, session_id: str, text: str) -> None:
    with directory._held_lock:  # type: ignore[attr-defined]
        directory._held.setdefault(session_id, {})[uuid4().hex] = HeldInput(SendInput(text=text), True)  # type: ignore[attr-defined]
    directory._keep_held(session_id)  # type: ignore[attr-defined]


def test_an_unchanged_held_state_is_not_written_again(app: FastAPI) -> None:
    directory = app.state.directory
    store = _SpyStore()
    directory.held_store = store
    _hold(directory, "s1", "one")
    directory._mark_login("s1")
    directory._mark_login("s1")  # set again: nothing new to write
    directory._keep_held("s1")
    assert store.saved == ["s1", "s1"]


def test_one_sessions_slow_write_holds_up_no_other_session(app: FastAPI) -> None:
    directory = app.state.directory
    stripes = len(directory._keeping_locks)
    slow = "slow"
    other = next(f"s{n}" for n in range(1000) if hash(f"s{n}") % stripes != hash(slow) % stripes)
    store = _SpyStore()
    store.slow = slow
    directory.held_store = store
    writing = threading.Thread(target=_hold, args=(directory, slow, "a large picture"))
    writing.start()
    assert store.started.wait(5)
    _hold(directory, other, "quick")  # not behind the slow one
    assert store.saved == [other]
    store.go_on.set()
    writing.join(5)
    assert store.saved == [other, slow]


def test_held_input_of_a_session_no_longer_known_is_deleted_at_start(
    make_app: Callable[..., FastAPI], tmux: FakeTmux
) -> None:
    first = make_app()
    sid = _held_on_a_dialog(first, tmux, "kept")
    first.state.directory.held_store.save("gone-session", HeldState(login_notice="notice"))
    assert sorted(_kept(first)) == sorted(["gone-session", sid])
    again = make_app()
    assert list(_kept(again)) == [sid]


def test_a_message_sent_while_a_session_is_archived_waits_then_is_refused(
    make_app: Callable[..., FastAPI], tmux: FakeTmux
) -> None:
    app = make_app()
    sid = _held_on_a_dialog(app, tmux, "held before")
    directory, archive = app.state.directory, app.state.directory.archive_store
    keep = archive.keep
    outcome: list[object] = []

    def send() -> None:
        try:
            outcome.append(directory.send_or_hold(sid, SendInput(text="during", enter=True)))
        except Exception as error:  # noqa: BLE001 - the outcome is what the test reads
            outcome.append(error)

    sender = threading.Thread(target=send)

    def keep_while_one_sends(*args: object, **kwargs: object) -> None:
        keep(*args, **kwargs)
        sender.start()
        sender.join(0.3)
        assert sender.is_alive()  # waits for the close: never held unseen between keep and close

    archive.keep = keep_while_one_sends
    client, auth = _client(app)
    assert client.post(f"/v1/sessions/{sid}/archive", headers=auth).status_code in (200, 204)
    sender.join(5)
    assert [type(o).__name__ for o in outcome] in (["Conflict"], ["NotFound"])  # the sender is told
    assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["held_not_sent"] == 1
