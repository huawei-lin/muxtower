"""An ended OpenCode session's conversation, read from OpenCode's own SQLite store (`opencode.db`), read-only.

The same file holds the owner's provider tokens (`account`, `credential`, `session_share.secret`). So the
connection is opened read-only (`mode=ro`) with an authorizer installed before its first statement: it allows
reading only the columns listed in `READABLE`, and a transaction (BEGIN and COMMIT). Everything else is denied:
other tables and columns, ATTACH, PRAGMA, any write. There is no fallback that allows everything. The reads run in
one read transaction: in WAL mode, which the live OpenCodes on the same file use, that is one consistent snapshot.
There is no page copy (no backup API, no `immutable=1`): a copy would hold the token pages the authorizer keeps
out, and the file is shared with every live OpenCode on that data directory. Read-only never makes or changes the
database file itself; opening a cleanly closed WAL database may create its empty `-wal` and `-shm` sidecars, as the
same user, which OpenCode then uses as its own (harmless)."""

import json
import logging
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from muxtower.errors import Unavailable

logger = logging.getLogger(__name__)

UNREADABLE = "this OpenCode's history cannot be read"
# What may be read: (table, column). Nothing else of the file, ever.
READABLE = frozenset({
    ("session", "id"), ("session", "title"), ("session", "directory"), ("session", "time_updated"),
    ("message", "id"), ("message", "session_id"), ("message", "time_created"), ("message", "data"),
    ("part", "id"), ("part", "message_id"), ("part", "session_id"), ("part", "data"),
})  # fmt: skip
TRANSACTION = frozenset({"BEGIN", "COMMIT", "ROLLBACK"})  # the snapshot's own
# SQLite's callbacks for functions our queries use: none (no function is called). Listed here, by name, if a
# test ever shows SQLite raising one of its own during a legitimate read.
FUNCTIONS: frozenset[str] = frozenset()

SESSION = "SELECT title, directory, time_updated FROM session WHERE id = ?"
MESSAGES = "SELECT id, data, time_created FROM message WHERE session_id = ? ORDER BY time_created, id"
PARTS = "SELECT id, message_id, data FROM part WHERE session_id = ? ORDER BY message_id, id"
KEPT = "SELECT id FROM session WHERE id = ?"

_warned: set[str] = set()
_warned_lock = threading.Lock()
WARNED_KEPT = 100


@dataclass(frozen=True)
class StoredSession:
    title: str | None
    directory: str | None
    time_updated: int | None
    messages: list[dict[str, Any]]  # as the server's GET /session/{id}/message gives them: {info, parts}


def authorize(action: int, first: str | None, second: str | None, _db: str | None, _trigger: str | None) -> int:
    """The production authorizer: only the reads `READABLE` lists, and the snapshot's transaction."""
    if action == sqlite3.SQLITE_SELECT:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ and (first, second) in READABLE:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_TRANSACTION and (first or "").upper() in TRANSACTION:
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and second in FUNCTIONS:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _open(db: Path) -> sqlite3.Connection:
    """Read-only, the authorizer installed before its first statement. Unavailable when it cannot be opened."""
    try:
        connection = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, isolation_level=None)
    except (sqlite3.Error, OSError, ValueError) as exc:
        raise _unreadable(db, exc) from None
    connection.set_authorizer(authorize)
    return connection


def has_session(db: Path, session_id: str) -> bool:
    """Blocking. Whether OpenCode still keeps the session (not deleted there). Unavailable when the file cannot be
    opened or read, logged once per file."""
    connection = _open(db)
    try:
        return connection.execute(KEPT, (session_id,)).fetchone() is not None
    except sqlite3.Error as exc:
        raise _unreadable(db, exc) from None
    finally:
        connection.close()


def read_session(db: Path, session_id: str) -> StoredSession:
    """Blocking. The session's messages and parts, in one snapshot. Unavailable when the file cannot be opened or
    read (missing, another schema, a read denied), logged once per file."""
    connection = _open(db)
    try:
        connection.execute("BEGIN")
        try:
            found = connection.execute(SESSION, (session_id,)).fetchone()
            messages = connection.execute(MESSAGES, (session_id,)).fetchall()
            parts = connection.execute(PARTS, (session_id,)).fetchall()
        finally:
            connection.execute("COMMIT")
    except sqlite3.Error as exc:
        raise _unreadable(db, exc) from None
    finally:
        connection.close()
    title, directory, updated = found if found else (None, None, None)
    return StoredSession(
        title=title if isinstance(title, str) else None,
        directory=directory if isinstance(directory, str) else None,
        time_updated=updated if isinstance(updated, int) else None,
        messages=_messages(session_id, messages, parts),
    )


def _messages(session_id: str, messages: list[Any], parts: list[Any]) -> list[dict[str, Any]]:
    """Rows → the server's message shape: each message's info (its stored data, with its ids) and its parts."""
    by_message: dict[str, list[dict[str, Any]]] = {}
    for pid, mid, data in parts:
        part = {**_json(data), "id": pid, "messageID": mid, "sessionID": session_id}
        by_message.setdefault(mid, []).append(part)
    said = []
    for mid, data, _created in messages:
        info = {**_json(data), "id": mid, "sessionID": session_id}
        said.append({"info": info, "parts": by_message.get(mid, [])})
    return said


def _json(data: Any) -> dict[str, Any]:
    try:
        found = json.loads(data) if isinstance(data, str | bytes) else None
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _unreadable(db: Path, exc: BaseException) -> Unavailable:
    key = str(db)
    with _warned_lock:
        first = key not in _warned
        if first:
            if len(_warned) >= WARNED_KEPT:
                _warned.clear()
            _warned.add(key)
    if first:
        logger.warning("OpenCode store %s cannot be read: %s", db, type(exc).__name__)
    return Unavailable(UNREADABLE)
