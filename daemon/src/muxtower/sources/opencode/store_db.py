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
    ("session", "time_created"), ("session", "parent_id"),  # `FOUND`: a session muxtower never recorded the id of
    ("message", "id"), ("message", "session_id"), ("message", "time_created"), ("message", "data"),
    ("part", "id"), ("part", "message_id"), ("part", "session_id"), ("part", "time_created"), ("part", "data"),
})  # fmt: skip
TRANSACTION = frozenset({"BEGIN", "COMMIT", "ROLLBACK"})  # the snapshot's own
# SQLite's callbacks for functions our queries use, by name: `count` (USAGE_SIZE: how many parts a session has,
# so a first read of its usage can say how far it got). It counts rows of a column READABLE allows; nothing else.
FUNCTIONS: frozenset[str] = frozenset({"count"})

SESSION = "SELECT title, directory, time_updated FROM session WHERE id = ?"
MESSAGES = "SELECT id, data, time_created FROM message WHERE session_id = ? ORDER BY time_created, id"
PARTS = "SELECT id, message_id, data FROM part WHERE session_id = ? ORDER BY message_id, id"
KEPT = "SELECT id FROM session WHERE id = ?"
# The top-level sessions (no parent: a subagent's has one) started in one of two folders within a time range (ms).
# Only those last written to by a time: one still going on after a session ended is another's.
FOUND = (
    "SELECT id FROM session WHERE directory IN (?, ?) AND parent_id IS NULL AND time_created BETWEEN ? AND ? "
    "AND time_updated <= ? ORDER BY time_created, id"
)
OLDER = "an older OpenCode store (no session.parent_id): never-linked sessions are not looked for in it"
# Usage (`tokens/readers.py`, `opencode-store`): a session's parts after a cursor, in the order they were first
# written (`time_created`, then the id within one millisecond), a bounded batch; the messages they belong to; how
# many parts it has.
USAGE_PARTS = (
    "SELECT id, message_id, time_created, data FROM part WHERE session_id = ? "
    "AND (time_created > ? OR (time_created = ? AND id > ?)) ORDER BY time_created, id LIMIT ?"
)
USAGE_MESSAGES = "SELECT id, data FROM message WHERE id IN ({})"
USAGE_SIZE = "SELECT count(*) FROM part WHERE session_id = ?"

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


def sessions_in(db: Path, directories: tuple[str, str], since: int, until: int, updated_by: int) -> list[str]:
    """Blocking. The top-level sessions OpenCode started in either folder (as it stores it: the resolved path)
    between `since` and `until` (ms), last written to by `updated_by`. Unavailable when the file cannot be opened
    or read, logged once per file; an older schema without `parent_id` is told as such, once per file."""
    connection = _open(db)
    try:
        rows = connection.execute(FOUND, (*directories, since, until, updated_by)).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such column" not in str(exc):
            raise _unreadable(db, exc) from None
        if _first_warning(f"older:{db}"):
            logger.warning("OpenCode store %s: %s", db, OLDER)
        raise Unavailable(UNREADABLE) from None
    except sqlite3.Error as exc:
        raise _unreadable(db, exc) from None
    finally:
        connection.close()
    return [row[0] for row in rows if isinstance(row[0], str)]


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


@dataclass(frozen=True)
class UsageBatch:
    parts: list["UsagePart"]  # in the order they were first written
    rows: int  # rows read (a full batch: there may be more)
    last: tuple[int, str] | None  # the cursor past the last row read (a row passed over included)
    read: int  # the bytes of data read
    size: int | None  # how many parts the session has, when asked


@dataclass(frozen=True)
class UsagePart:
    id: str
    time_created: int  # ms: when it was first written
    data: dict[str, Any]
    message: dict[str, Any]  # its message's data ({} when it is not there)


def read_usage(db: Path, session_id: str, after: tuple[int, str], limit: int, count: bool = False) -> UsageBatch:
    """Blocking. Up to `limit` of the session's parts first written after `after` (its time_created, its id;
    (0, "") for the first), each with its message's data, in one snapshot; and, when `count`, how many parts it
    has. Unavailable when the file cannot be opened or read, logged once per file."""
    connection = _open(db)
    try:
        connection.execute("BEGIN")
        try:
            rows = connection.execute(USAGE_PARTS, (session_id, after[0], after[0], after[1], limit)).fetchall()
            ids = sorted({mid for _, mid, _, _ in rows if isinstance(mid, str)})
            messages = (
                connection.execute(USAGE_MESSAGES.format(",".join("?" * len(ids))), ids).fetchall() if ids else []
            )
            size = connection.execute(USAGE_SIZE, (session_id,)).fetchone()[0] if count else None
        finally:
            connection.execute("COMMIT")
    except sqlite3.Error as exc:
        raise _unreadable(db, exc) from None
    finally:
        connection.close()
    by_id = {mid: _json(data) for mid, data in messages}
    read = sum(len(data) for *_, data in rows if isinstance(data, str | bytes)) + sum(
        len(data) for _, data in messages if isinstance(data, str | bytes)
    )
    parts = [
        UsagePart(pid, created, _json(data), by_id.get(mid, {}))
        for pid, mid, created, data in rows
        if isinstance(pid, str) and isinstance(created, int)
    ]
    last = (
        (rows[-1][2], rows[-1][0]) if rows and isinstance(rows[-1][2], int) and isinstance(rows[-1][0], str) else None
    )
    return UsageBatch(parts, len(rows), last, read, size if isinstance(size, int) else None)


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


def _first_warning(key: str) -> bool:
    """Whether `key` is told for the first time (then it is remembered)."""
    with _warned_lock:
        if key in _warned:
            return False
        if len(_warned) >= WARNED_KEPT:
            _warned.clear()
        _warned.add(key)
        return True


def _unreadable(db: Path, exc: BaseException) -> Unavailable:
    if _first_warning(str(db)):
        logger.warning("OpenCode store %s cannot be read: %s", db, type(exc).__name__)
    return Unavailable(UNREADABLE)
