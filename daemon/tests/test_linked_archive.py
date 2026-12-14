"""An ended OpenCode session read from OpenCode's own database (plan commit 15): read-only, through the production
authorizer (no token table, no ATTACH, no PRAGMA, no write), in one read transaction; the `opencode-db` format
that the archive keeps as its locator. A temporary database with the observed schema and made-up rows only."""

import base64
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.errors import Unavailable
from muxtower.sessions.models import ConversationItemKind as Kind
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS, agent_id_of, file_of
from muxtower.sources import linked as linked_registry
from muxtower.sources.linked import LinkedProtocol
from muxtower.sources.opencode import archive, store_db
from muxtower.sources.opencode.actions import OpenCodeActions
from muxtower.sources.opencode.link import LinkState
from muxtower.sources.opencode.ports import Event
from muxtower.sources.opencode.state import OpenCodeTracker
from tests.fakes import FakeTmux
from tests.test_linked_answers import Server, _up
from tests.test_linked_state import RUNTIME, created

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n").decode()
SCHEMA = """
CREATE TABLE session (id TEXT PRIMARY KEY, project_id TEXT, title TEXT, directory TEXT, time_created INTEGER,
                      time_updated INTEGER, parent_id TEXT);
CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, time_updated INTEGER, data TEXT);
CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT, session_id TEXT, time_created INTEGER, data TEXT);
CREATE TABLE account (id TEXT PRIMARY KEY, email TEXT, access_token TEXT);
CREATE TABLE credential (id TEXT PRIMARY KEY, provider TEXT, secret TEXT);
CREATE TABLE session_share (session_id TEXT PRIMARY KEY, secret TEXT, url TEXT);
"""


def make_db(path: Path) -> Path:
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA)
    db.executemany(
        "INSERT INTO session (id, project_id, title, directory, time_created, time_updated) VALUES (?, ?, ?, ?, ?, ?)",
        [
            ("ses_a", "acme", "Plan the launch", "/srv/app", 1, 9),
            ("ses_b", "acme", "Another", "/srv/app", 1, 9),
        ],
    )
    db.executemany(
        "INSERT INTO message VALUES (?, ?, ?, ?, ?)",
        [
            ("msg_1", "ses_a", 1, 1, '{"role": "user"}'),
            ("msg_2", "ses_a", 2, 2, '{"role": "assistant", "finish": "stop", "time": {"completed": 3}}'),
            ("msg_9", "ses_b", 1, 1, '{"role": "user"}'),
        ],
    )
    db.executemany(
        "INSERT INTO part VALUES (?, ?, ?, ?, ?)",
        [
            ("prt_1", "msg_1", "ses_a", 1, '{"type": "text", "text": "Plan the launch"}'),
            (
                "prt_2",
                "msg_1",
                "ses_a",
                1,
                f'{{"type": "file", "mime": "image/png", "url": "data:image/png;base64,{PNG}"}}',
            ),
            ("prt_3", "msg_2", "ses_a", 2, '{"type": "text", "text": "Here is the plan."}'),
            ("prt_9", "msg_9", "ses_b", 1, '{"type": "text", "text": "elsewhere"}'),
        ],
    )
    db.execute("INSERT INTO account VALUES ('acc', 'someone@example.com', 'dummy-access')")
    db.execute("INSERT INTO credential VALUES ('cred', 'acme', 'dummy-secret')")
    db.execute("INSERT INTO session_share VALUES ('ses_a', 'dummy-share', 'https://example.com/s')")
    db.commit()
    db.close()
    return path


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return make_db(tmp_path / "opencode.db")


def test_a_session_is_read_with_its_messages_and_parts(db: Path) -> None:
    stored = store_db.read_session(db, "ses_a")
    assert (stored.title, stored.directory, stored.time_updated) == ("Plan the launch", "/srv/app", 9)
    assert [m["info"]["id"] for m in stored.messages] == ["msg_1", "msg_2"]
    assert [p["id"] for p in stored.messages[0]["parts"]] == ["prt_1", "prt_2"]
    assert stored.messages[0]["info"]["sessionID"] == "ses_a"
    assert stored.messages[1]["parts"][0]["messageID"] == "msg_2"


def _guarded(db: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True)
    connection.set_authorizer(store_db.authorize)
    return connection


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT secret FROM credential",
        "SELECT * FROM account",
        "SELECT secret FROM session_share",
        "SELECT project_id FROM session",  # a column of a readable table that is not listed
        "ATTACH DATABASE ':memory:' AS other",
        "PRAGMA table_info(credential)",
        "PRAGMA journal_mode",
        "SELECT name FROM sqlite_master",
        "INSERT INTO session (id) VALUES ('x')",
        "SELECT * FROM message",  # every column: some are not listed
    ],
)
def test_the_production_authorizer_denies_everything_else(db: Path, statement: str) -> None:
    with pytest.raises(sqlite3.DatabaseError, match="not authorized|prohibited"):
        _guarded(db).execute(statement).fetchall()


def test_the_reads_are_one_transaction(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[int, str | None]] = []
    original = store_db.authorize

    def spy(action: int, first: str | None, second: str | None, db_name: str | None, trigger: str | None) -> int:
        seen.append((action, first))
        return original(action, first, second, db_name, trigger)

    monkeypatch.setattr(store_db, "authorize", spy)
    store_db.read_session(db, "ses_a")
    transactions = [first for action, first in seen if action == sqlite3.SQLITE_TRANSACTION]
    assert transactions == ["BEGIN", "COMMIT"]
    assert seen[0] == (sqlite3.SQLITE_TRANSACTION, "BEGIN") and seen[-1] == (sqlite3.SQLITE_TRANSACTION, "COMMIT")
    assert {action for action, _ in seen} <= {sqlite3.SQLITE_TRANSACTION, sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ}


def test_a_store_that_cannot_be_read_is_unavailable_and_told_once(tmp_path: Path, caplog: Any) -> None:
    other = tmp_path / "other.db"
    sqlite3.connect(other).execute("CREATE TABLE session (id TEXT)").connection.commit()
    caplog.set_level(logging.WARNING, logger="muxtower.sources.opencode.store_db")
    for _ in range(2):
        with pytest.raises(Unavailable):
            store_db.read_session(other, "ses_a")  # another schema: a column missing
    with pytest.raises(Unavailable):
        store_db.read_session(tmp_path / "missing.db", "ses_a")
    told = [r for r in caplog.records if "cannot be read" in r.getMessage()]
    assert len(told) == 2  # once per file
    assert not (tmp_path / "missing.db").exists()  # read-only: the database itself is never made


def test_the_locator_names_the_store_and_the_session(db: Path, tmp_path: Path) -> None:
    data = db.parent
    (data / "opencode").mkdir()
    db.rename(data / "opencode" / "opencode.db")
    locator = archive.locate("ses_a", env={"XDG_DATA_HOME": str(data)})
    assert locator == f"{data}/opencode/opencode.db#ses_a"
    assert archive.locate("ses_a", env={}, home=tmp_path / "nobody") is None  # no store there
    assert agent_id_of(locator, "opencode-db") == "ses_a"
    assert file_of(locator, "opencode-db") == f"{data}/opencode/opencode.db"
    assert file_of("/w/a.jsonl", "claude-jsonl") == "/w/a.jsonl"
    items = TRANSCRIPT_FORMATS["opencode-db"].store(locator)  # type: ignore[misc]
    shown = items.after(0, 50)
    assert [(i.kind, i.text) for i in shown] == [
        (Kind.PROMPT, "Plan the launch"),
        (Kind.PROMPT, None),
        (Kind.REPLY, "Here is the plan."),
        (Kind.RESULT, None),
    ]
    assert items.image(shown[1].seq, 0) == PNG


# --- archived through the app ----------------------------------------------------------------------------------------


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


def test_an_archived_linked_pane_is_read_from_the_store(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    (data / "opencode").mkdir(parents=True)
    make_db(data / "opencode" / "opencode.db")
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    session_id, _ = _up(linked_app, tmux, tmp_path, created("ses_a"))
    assert linked_app.state.sessions.repo.get(session_id).agent_id == "ses_a"  # its link said which
    linked_app.state.archiver.archive(session_id)
    record = linked_app.state.archiver.archive_store.record(session_id)
    assert record.transcript == f"{data}/opencode/opencode.db#ses_a" and record.items is not None
    directory = linked_app.state.directory
    said = directory.conversation(session_id, 0, 50)
    assert said.thread == "ses_a"
    assert [i.text for i in said.items if i.kind == Kind.REPLY] == ["Here is the plan."]
    image = next(i for i in said.items if i.media)
    assert directory._inline_data(session_id, image.seq, 0) == PNG


def test_an_archived_linked_pane_without_its_store_keeps_its_items(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "nothing-here"))
    session_id, link = _up(linked_app, tmux, tmp_path, created("ses_a"))
    linked_app.state.archiver.archive(session_id)
    record = linked_app.state.archiver.archive_store.record(session_id)
    assert record.transcript is None and record.items is not None  # what the pane showed, kept as before


def test_an_archive_outlives_its_session_in_the_store(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    (data / "opencode").mkdir(parents=True)
    db = make_db(data / "opencode" / "opencode.db")
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    session_id, link = _up(linked_app, tmux, tmp_path, created("ses_a"))
    link.on_event(Event("message.updated", {"info": {"id": "msg_7", "role": "assistant", "sessionID": "ses_a"}}))
    shown = {"id": "prt_7", "messageID": "msg_7", "sessionID": "ses_a", "type": "text", "text": "What the pane showed."}
    link.on_event(Event("message.part.updated", {"part": shown}))
    linked_app.state.archiver.archive(session_id)
    record = linked_app.state.archiver.archive_store.record(session_id)
    assert record.transcript is not None and record.items is not None  # the locator, and the items beside it
    directory = linked_app.state.directory
    assert "Here is the plan." in [i.text for i in directory.conversation(session_id, 0, 50).items]  # the store's
    with sqlite3.connect(db) as owner:  # the owner deletes the session in OpenCode
        owner.execute("DELETE FROM part WHERE session_id = 'ses_a'")
        owner.execute("DELETE FROM message WHERE session_id = 'ses_a'")
        owner.execute("DELETE FROM session WHERE id = 'ses_a'")
    assert [i.text for i in directory.conversation(session_id, 0, 50).items] == ["What the pane showed."]
    db.unlink()  # or the store is gone (a migration, another schema): the same
    assert [i.text for i in directory.conversation(session_id, 0, 50).items] == ["What the pane showed."]


def test_an_archived_linked_pane_resumes_its_own_conversation_and_links_to_it(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    data = tmp_path / "data"
    (data / "opencode").mkdir(parents=True)
    make_db(data / "opencode" / "opencode.db")
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    session_id, _ = _up(linked_app, tmux, tmp_path, created("ses_a"))
    sessions = linked_app.state.sessions
    linker = sessions.linker
    linked_app.state.archiver.archive(session_id)
    launched: list[Any] = []
    linker.launched = lambda record, password: launched.append(record)
    _, token = linked_app.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {token}"}
    client = TestClient(linked_app)
    listed = {s["id"]: s for s in client.get("/v1/sessions", headers=auth).json()}[session_id]
    assert listed["capabilities"]["resume"] and listed["resume_blocked"] is None
    assert client.post(f"/v1/sessions/{session_id}/resume", headers=auth).status_code == 200
    pane = next(reversed(tmux.panes.values()))
    argv = list(pane.argv)
    pane.info = replace(pane.info, pid=100)  # the process the fake /proc says listens on 4096
    assert argv[-2:] == ["--session", "ses_a"]  # its own conversation, by the id its link said
    assert argv.count("--hostname") == 1 and argv.count("--session") == 1  # its server's options once, as at launch
    assert [r.id for r in launched] == [session_id]  # linked as any launch
    server.permissions, server.questions = [], []
    server.sessions = [{"id": "ses_a", "time": {"updated": 1}}, {"id": "ses_b", "time": {"updated": 9}}]
    linker._start(sessions.repo.get(session_id), 4096, "pw")
    linker._links[session_id].link._set(LinkState.UP)  # it listens: linked, and read (as on connecting)
    linker._read_again(session_id, linker._links[session_id])
    assert linker.current(session_id) == "ses_a"  # at once, before any activity; not the newer ses_b
    assert linked_app.state.directory.get(session_id).remote_id == "ses_a"


def test_the_store_says_whether_it_still_keeps_a_session(db: Path, tmp_path: Path) -> None:
    assert store_db.has_session(db, "ses_a") and not store_db.has_session(db, "ses_gone")
    assert archive.kept(f"{db}#ses_a") and not archive.kept(f"{db}#ses_gone")
    assert not archive.kept(f"{tmp_path / 'no.db'}#ses_a")  # no store: not kept (Unavailable, logged once)
    assert not archive.kept("no-locator")


@pytest.mark.parametrize("gone", ["deleted", "store", "items-only"])
def test_an_archived_linked_pane_whose_conversation_is_gone_is_not_resumed(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server, monkeypatch: pytest.MonkeyPatch, gone: str
) -> None:
    """Its store is OpenCode's one database: the file outlives a session deleted there."""
    from fastapi.testclient import TestClient

    data = tmp_path / "data"
    (data / "opencode").mkdir(parents=True)
    path = make_db(data / "opencode" / "opencode.db")
    monkeypatch.setenv("XDG_DATA_HOME", str(data if gone != "items-only" else tmp_path / "elsewhere"))
    session_id, _ = _up(linked_app, tmux, tmp_path, created("ses_a"))
    linked_app.state.archiver.archive(session_id)
    record = linked_app.state.archiver.archive_store.record(session_id)
    assert (record.transcript is None) == (gone == "items-only")  # archived with its items only
    if gone == "deleted":
        with sqlite3.connect(path) as db:
            db.execute("DELETE FROM session WHERE id = 'ses_a'")
    elif gone == "store":
        for file in (data / "opencode").iterdir():
            file.unlink()
    _, token = linked_app.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {token}"}
    client = TestClient(linked_app)
    listed = {s["id"]: s for s in client.get("/v1/sessions", headers=auth).json()}[session_id]
    assert listed["resume_blocked"] == {
        "code": "transcript",
        "reason": "its conversation is gone from linked's history",
    }
    res = client.post(f"/v1/sessions/{session_id}/resume", headers=auth)
    assert res.status_code == 409 and "gone from linked's history" in res.text
    assert not any("--session" in p.argv for p in tmux.panes.values())  # never started on a missing one


def test_an_interrupted_linked_pane_reads_its_conversation_from_the_store(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "data"
    (data / "opencode").mkdir(parents=True)
    make_db(data / "opencode" / "opencode.db")
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    session_id, _ = _up(linked_app, tmux, tmp_path, created("ses_a"))
    sessions, directory = linked_app.state.sessions, linked_app.state.directory
    sessions.interrupt(sessions.repo.get(session_id))  # its machine restarted under it
    view = directory.get(session_id)
    assert view.interrupted_at and view.capabilities.conversation
    said = directory.conversation(session_id, 0, 50)
    assert [i.text for i in said.items if i.kind == Kind.REPLY] == ["Here is the plan."]
    for file in (data / "opencode").iterdir():
        file.unlink()  # its store gone
    with pytest.raises(Unavailable):
        directory.conversation(session_id, 0, 50)
