"""A pane whose OpenCode session id muxtower never learnt (it never linked): its conversation found in OpenCode's
store by its folder (as given and resolved: OpenCode keeps a symlinked folder as its target) and its time, when
exactly one unclaimed top-level session fits; kept as the link would have said it. A made-up database only."""

import json
import logging
import sqlite3
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.errors import Unavailable
from muxtower.sessions.archiving import relaunch_of
from muxtower.sessions.models import ConversationItemKind as Kind
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS
from muxtower.sources import linked as linked_registry
from muxtower.sources.linked import LinkedProtocol
from muxtower.sources.opencode import archive, store_db
from muxtower.sources.opencode.actions import OpenCodeActions
from muxtower.sources.opencode.state import OpenCodeTracker
from tests.fakes import FakeTmux
from tests.test_linked_answers import Server, _up
from tests.test_linked_archive import SCHEMA, _guarded
from tests.test_linked_state import RUNTIME, _launched

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def _ms(at: datetime) -> int:
    return int(at.timestamp() * 1000)


def store(path: Path, sessions: list[tuple[str, str, int, str | None]], updated: dict[str, int] | None = None) -> Path:
    """An opencode.db with these sessions (id, directory, created ms, parent), each with one exchange, last written
    to a millisecond after it started (or at `updated[id]`)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    for sid, directory, created, parent in sessions:
        db.execute(
            "INSERT INTO session (id, project_id, title, directory, time_created, time_updated, parent_id) "
            "VALUES (?, 'acme', 'Plan the launch', ?, ?, ?, ?)",
            (sid, directory, created, (updated or {}).get(sid, created + 1), parent),
        )
        user = '{"role": "user"}'
        db.execute("INSERT INTO message VALUES (?, ?, ?, ?, ?)", (f"u_{sid}", sid, created, created, user))
        db.execute(
            "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
            (f"a_{sid}", sid, created + 1, created + 1, '{"role": "assistant", "finish": "stop"}'),
        )
        db.execute(
            "INSERT INTO part VALUES (?, ?, ?, ?, ?)",
            (f"p_{sid}", f"a_{sid}", sid, created + 1, json.dumps({"type": "text", "text": f"Reply in {sid}"})),
        )
    db.execute("INSERT INTO credential VALUES ('cred', 'acme', 'dummy-secret')")
    db.commit()
    db.close()
    return path


# --- the store -------------------------------------------------------------------------------------------------------


def test_top_level_sessions_of_a_folder_within_a_time_are_found(tmp_path: Path) -> None:
    t = _ms(NOW)
    db = store(
        tmp_path / "opencode.db",
        [
            ("ses_a", "/real/app", t + 4000, None),
            ("ses_sub", "/real/app", t + 5000, "ses_a"),  # a subagent's: never a pane's own
            ("ses_other", "/real/other", t + 4000, None),
            ("ses_old", "/real/app", t - 3_600_000, None),
        ],
    )
    assert store_db.sessions_in(db, ("/link/app", "/real/app"), t, t + 60_000, t + 60_000) == ["ses_a"]
    assert store_db.sessions_in(db, ("/real/app", "/real/app"), t - 4_000_000, t + 60_000, t + 60_000) == [
        "ses_old",
        "ses_a",
    ]
    assert store_db.sessions_in(db, ("/real/app", "/real/app"), t, t + 60_000, t + 4000) == []  # written to later


def test_an_older_store_without_parent_id_is_told_as_such_once(tmp_path: Path, caplog: Any) -> None:
    db = tmp_path / "opencode.db"
    with sqlite3.connect(db) as old:
        old.executescript(SCHEMA.replace(", parent_id TEXT", ""))
    caplog.set_level(logging.WARNING, logger="muxtower.sources.opencode.store_db")
    for _ in range(2):
        with pytest.raises(Unavailable):
            store_db.sessions_in(db, ("/a", "/a"), 0, 1, 1)
    told = [r.getMessage() for r in caplog.records]
    assert len(told) == 1 and "older OpenCode store" in told[0] and "cannot be read" not in told[0]


@pytest.mark.parametrize(
    "statement",
    ["SELECT secret FROM credential", "SELECT * FROM session", "SELECT project_id FROM session"],
)
def test_the_new_columns_open_nothing_else(tmp_path: Path, statement: str) -> None:
    db = store(tmp_path / "opencode.db", [("ses_a", "/real/app", 1, None)])
    guarded = _guarded(db)
    assert guarded.execute("SELECT id, parent_id, time_created FROM session").fetchall() == [("ses_a", None, 1)]
    with pytest.raises(sqlite3.DatabaseError, match="not authorized|prohibited"):
        guarded.execute(statement).fetchall()


def test_a_symlinked_folder_is_found_by_its_target(tmp_path: Path) -> None:
    real = tmp_path / "volume" / "projects"
    real.mkdir(parents=True)
    link = tmp_path / "projects"
    link.symlink_to(real)
    data = tmp_path / "data"
    store(data / "opencode" / "opencode.db", [("ses_a", str(real), _ms(NOW) + 4000, None)])
    env = {"XDG_DATA_HOME": str(data)}
    assert archive.find(str(link), NOW, NOW + timedelta(minutes=5), env=env) == ["ses_a"]
    assert archive.find(str(real), NOW, NOW + timedelta(minutes=5), env=env) == ["ses_a"]
    assert archive.find(str(link), NOW + timedelta(minutes=1), NOW + timedelta(minutes=5), env=env) == []
    assert archive.find(str(link), NOW, NOW, env={"XDG_DATA_HOME": str(tmp_path / "none")}) == []  # no store


# --- through the app -------------------------------------------------------------------------------------------------


@pytest.fixture
def linked_app(make_app: Callable[..., FastAPI], tmp_path: Path) -> FastAPI:
    (tmp_path / "config" / "runtimes").mkdir(parents=True)
    (tmp_path / "config" / "runtimes" / "linked.toml").write_text(
        'transcript = "opencode-db"\nresume = ["--session"]\n' + RUNTIME
    )
    return make_app()


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Server:
    fake = Server()
    protocol = LinkedProtocol("opencode", "--hostname", fake.client, OpenCodeTracker, OpenCodeActions)  # type: ignore[arg-type]
    monkeypatch.setitem(linked_registry.LINKED_PROTOCOLS, "opencode", protocol)
    return fake


@pytest.fixture
def folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    """(the symlinked folder panes start in, its target, the store's path), XDG_DATA_HOME pointed at it."""
    real = tmp_path / "volume" / "projects"
    real.mkdir(parents=True)
    link = tmp_path / "projects"
    link.symlink_to(real)
    data = tmp_path / "data"
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    return link, real, data / "opencode" / "opencode.db"


def _never_linked(app: FastAPI, tmux: FakeTmux, cwd: Path) -> str:
    session_id, _ = _launched(app, tmux, cwd)  # launched, its link never up: no agent id
    for _ in range(500):  # its server never listens (a fake pane): told so at once, in the linker's thread
        if not app.state.sessions.linker.offers_conversation(session_id):
            break
        time.sleep(0.01)
    assert app.state.sessions.repo.get(session_id).agent_id is None
    return session_id


def _started_ms(app: FastAPI, session_id: str, after: float = 0.0) -> int:
    return _ms(app.state.sessions.repo.get(session_id).created_at) + int(after * 1000)


def test_a_never_linked_pane_is_found_when_archived(
    linked_app: FastAPI, tmux: FakeTmux, folders: tuple[Path, Path, Path]
) -> None:
    link, real, db = folders
    session_id = _never_linked(linked_app, tmux, link)
    store(db, [("ses_a", str(real), _started_ms(linked_app, session_id), None)])
    linked_app.state.archiver.archive(session_id)
    archived = linked_app.state.archiver.archive_store
    record = archived.record(session_id)
    assert record.transcript == f"{db}#ses_a"
    assert json.loads(record.relaunch)["agent_id"] == "ses_a"  # Resume resumes it
    assert linked_app.state.sessions.repo.agent_ids()["ses_a"] == session_id
    directory = linked_app.state.directory
    assert directory.get(session_id).capabilities.conversation
    said = directory.conversation(session_id, 0, 50)
    assert [i.text for i in said.items if i.kind == Kind.REPLY] == ["Reply in ses_a"]


@pytest.mark.parametrize("case", ["none", "two", "claimed", "subagent-only", "before-it"])
def test_nothing_is_taken_unless_exactly_one_unclaimed_fits(
    linked_app: FastAPI, tmux: FakeTmux, folders: tuple[Path, Path, Path], case: str, caplog: Any
) -> None:
    link, real, db = folders
    session_id = _never_linked(linked_app, tmux, link)
    t = _started_ms(linked_app, session_id)
    rows: dict[str, list[tuple[str, str, int, str | None]]] = {
        "none": [],
        "two": [("ses_a", str(real), t, None), ("ses_b", str(link), t + 1, None)],
        "claimed": [("ses_a", str(real), t, None)],
        "subagent-only": [("ses_sub", str(real), t, "ses_elsewhere")],
        "before-it": [("ses_a", str(real), t - 4000 - 60_000, None)],
    }
    store(db, rows[case] or [("ses_far", "/elsewhere", t, None)])
    if case == "claimed":
        linked_app.state.sessions.repo.note_agent_ids("another-session", ["ses_a"])
    caplog.set_level(logging.INFO, logger="muxtower.sessions.finding")
    linked_app.state.archiver.archive(session_id)
    record = linked_app.state.archiver.archive_store.record(session_id)
    assert record.transcript is None and json.loads(record.relaunch)["agent_id"] is None
    assert len([r for r in caplog.records if "no conversation of its own" in r.getMessage()]) == 1
    from fastapi.testclient import TestClient

    _, token = linked_app.state.tokens.create("phone")
    res = TestClient(linked_app).get(
        f"/v1/sessions/{session_id}/conversation", headers={"Authorization": f"Bearer {token}"}
    )
    assert res.status_code == 409 and res.json()["detail"] == "No conversation yet"  # said plainly, as before 409


def test_an_interrupted_never_linked_pane_is_found(
    linked_app: FastAPI, tmux: FakeTmux, folders: tuple[Path, Path, Path]
) -> None:
    link, real, db = folders
    session_id = _never_linked(linked_app, tmux, link)
    store(db, [("ses_a", str(real), _started_ms(linked_app, session_id), None)])
    sessions, directory = linked_app.state.sessions, linked_app.state.directory
    sessions.interrupt(sessions.repo.get(session_id))  # its machine restarted under it
    assert sessions.repo.get(session_id).agent_id == "ses_a"
    view = directory.get(session_id)
    assert view.interrupted_at and view.capabilities.conversation
    assert [i.text for i in directory.conversation(session_id, 0, 50).items if i.kind == Kind.REPLY] == [
        "Reply in ses_a"
    ]


def test_sessions_kept_before_this_looked_are_found_once_at_start(
    linked_app: FastAPI, tmux: FakeTmux, folders: tuple[Path, Path, Path]
) -> None:
    link, real, db = folders
    sessions, directory = linked_app.state.sessions, linked_app.state.directory
    archive_store = linked_app.state.archiver.archive_store
    archived_id = _never_linked(linked_app, tmux, link)
    # As an older daemon archived it: no locator, no items, no agent id in its relaunch.
    view = directory.get(archived_id)
    relaunch = relaunch_of(sessions.repo.get(archived_id), None, "opencode-db")
    sessions.repo.delete(archived_id)
    archive_store.keep(view, None, None, relaunch)
    assert not directory.get(archived_id).capabilities.conversation
    time.sleep(0.01)
    interrupted_id = _never_linked(linked_app, tmux, link)  # in the same folder, after it
    record = sessions.repo.get(interrupted_id)
    record.interrupted_at = record.created_at + timedelta(seconds=10)  # as an older daemon interrupted it
    sessions.repo.upsert(record)
    store(
        db,
        [
            ("ses_a", str(real), _ms(view.created_at), None),  # before it was archived
            ("ses_b", str(real), _started_ms(linked_app, interrupted_id, after=4), None),
        ],
    )
    directory.stored_finder.backfill()
    assert archive_store.record(archived_id).transcript == f"{db}#ses_a"
    assert json.loads(archive_store.record(archived_id).relaunch)["agent_id"] == "ses_a"
    assert sessions.repo.get(interrupted_id).agent_id == "ses_b"  # ses_a in its window too, but claimed by then
    assert directory.get(archived_id).capabilities.conversation
    assert [i.text for i in directory.conversation(archived_id, 0, 50).items if i.kind == Kind.REPLY] == [
        "Reply in ses_a"
    ]


def test_a_linked_pane_archived_before_its_first_message_takes_nothing(
    linked_app: FastAPI, tmux: FakeTmux, folders: tuple[Path, Path, Path], server: Server
) -> None:
    """Once linked, its link said which conversation it had: none. One started in its folder meanwhile (an adopted
    OpenCode, the owner's own terminal) is another's, never taken, at archive or at a later start."""
    link, real, db = folders
    session_id, _ = _up(linked_app, tmux, link)  # linked, no session of OpenCode's: no first message
    store(db, [("ses_other", str(real), _started_ms(linked_app, session_id), None)])
    linked_app.state.archiver.archive(session_id)
    archive_store = linked_app.state.archiver.archive_store
    record = archive_store.record(session_id)
    relaunch = json.loads(record.relaunch)
    assert record.transcript is None and relaunch["agent_id"] is None
    assert relaunch["linked"] is True and relaunch["looked"] is True
    linked_app.state.directory.stored_finder.backfill()
    assert archive_store.record(session_id).transcript is None


def test_a_conversation_written_to_after_the_session_ended_is_another_s(
    linked_app: FastAPI, tmux: FakeTmux, folders: tuple[Path, Path, Path]
) -> None:
    link, real, db = folders
    session_id = _never_linked(linked_app, tmux, link)
    t = _started_ms(linked_app, session_id)
    store(db, [("ses_live", str(real), t, None)], updated={"ses_live": t + 3_600_000})  # still going on, elsewhere
    linked_app.state.archiver.archive(session_id)
    assert linked_app.state.archiver.archive_store.record(session_id).transcript is None


def test_an_old_record_is_looked_at_once(
    linked_app: FastAPI, tmux: FakeTmux, folders: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    link, _, db = folders
    sessions, directory = linked_app.state.sessions, linked_app.state.directory
    archive_store = linked_app.state.archiver.archive_store
    session_id = _never_linked(linked_app, tmux, link)
    view, relaunch = directory.get(session_id), relaunch_of(sessions.repo.get(session_id), None, "opencode-db")
    sessions.repo.delete(session_id)
    archive_store.keep(view, None, None, relaunch)  # as an older daemon archived it
    store(db, [])  # nothing of its own in the store
    asked: list[str] = []
    kind = TRANSCRIPT_FORMATS["opencode-db"]
    monkeypatch.setitem(
        TRANSCRIPT_FORMATS, "opencode-db", replace(kind, find=lambda *a: asked.append("find") or kind.find(*a))
    )
    directory.stored_finder.backfill()
    directory.stored_finder.backfill()
    assert asked == ["find"]  # the second start does not look again
    assert json.loads(archive_store.record(session_id).relaunch)["looked"] is True
