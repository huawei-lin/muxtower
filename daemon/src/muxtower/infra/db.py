"""SQLite access: one shared connection guarded by a lock, plus numbered migrations
(infra/migrations/NNN_name.sql).

One long-lived connection instead of open/close per call: closing the last connection checkpoints the
WAL, and on slow disks every commit's fsync dominated request time. WAL + synchronous=NORMAL is the
standard durable-enough setting (a power cut can lose the last commit, never corrupt the file)."""

import logging
import os
import sqlite3
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from importlib import resources
from pathlib import Path

logger = logging.getLogger("muxtower.db")


def _comment_only(chunk: str) -> bool:
    return all(not line.strip() or line.strip().startswith("--") for line in chunk.splitlines())


def statements(script: str) -> list[str]:
    """A migration's statements, one by one: cut at each ";" that ends a complete statement for SQLite
    (`sqlite3.complete_statement`), so one inside a comment, a string literal or a trigger's body is not a cut.
    Empty and comment-only pieces are dropped; a last statement without its ";" is kept."""
    found: list[str] = []
    start = 0
    for at, char in enumerate(script):
        if char == ";" and sqlite3.complete_statement(script[start : at + 1]):
            found.append(script[start : at + 1])
            start = at + 1
    found.append(script[start:])
    return [s.strip() for s in found if s.strip() and not _comment_only(s)]


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._depth = 0  # transactions open (`transaction`), on the thread holding the lock

    def _connection(self) -> sqlite3.Connection:
        if self._conn is None:
            if not self.path.parent.exists():
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)  # the daemon's data: its owner's only
            if not self.path.exists():
                os.close(os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600))  # never readable by others, not even once
            conn = sqlite3.connect(self.path, timeout=5, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("PRAGMA foreign_keys = ON")
            self._owner_only()
            self._conn = conn
        return self._conn

    def _owner_only(self) -> None:
        """The database and its WAL files are its owner's alone (0600): they hold the owner's messages and session
        data. One others could read (an older install's) is made so; one that cannot be changed is logged."""
        for path in (self.path, Path(f"{self.path}-wal"), Path(f"{self.path}-shm")):
            try:
                if path.exists() and path.stat().st_mode & 0o077:
                    path.chmod(0o600)
            except OSError as error:
                logger.warning("%s: could not make it its owner's only (%s)", path.name, error.strerror)

    @property
    def in_transaction(self) -> bool:
        """Read under `connect`: whether a `transaction` is open, whose writes may still be rolled back."""
        return self._depth > 0

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """A transaction on the shared connection: commits on success, rolls back on error. Inside
        `transaction` it is a savepoint of that one: its error rolls back its own writes, and the outer
        transaction commits or rolls back everything."""
        with self._lock:
            conn = self._connection()
            if self._depth:
                with self._savepoint(conn):
                    yield conn
                return
            with conn:
                yield conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """One transaction for several stores: every `connect` inside it (on this thread, which holds the
        lock throughout) joins it, and all of it commits at the end, or none of it on an error."""
        with self._lock:
            conn = self._connection()
            if self._depth:
                with self._savepoint(conn):
                    yield conn
                return
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                self._depth = 1
                try:
                    yield conn
                finally:
                    self._depth = 0

    @contextmanager
    def _savepoint(self, conn: sqlite3.Connection) -> Iterator[None]:
        self._depth += 1
        conn.execute("SAVEPOINT nested")  # the same name nests: each refers to the latest open one
        try:
            yield
        except BaseException:
            conn.execute("ROLLBACK TO nested")
            conn.execute("RELEASE nested")
            raise
        else:
            conn.execute("RELEASE nested")
        finally:
            self._depth -= 1

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def migrate(self, after: Mapping[str, Callable[[sqlite3.Connection, bool], None]] | None = None) -> None:
        """Applies each migration not applied yet, in order, all in one transaction. `after`: what to run as a
        version is applied, on the same connection (so it commits, or not, with it), told whether this is a fresh
        install (no migration applied before: every database since the first has some)."""
        with self.connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY)")
            applied = {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}
            fresh = not applied
            migrations = resources.files("muxtower.infra.migrations").iterdir()
            scripts = sorted((f for f in migrations if f.name.endswith(".sql")), key=lambda f: f.name)
            for script in scripts:
                version = script.name.removesuffix(".sql")
                if version in applied:
                    continue
                for statement in statements(script.read_text()):  # one by one: executescript would commit
                    conn.execute(statement)
                if after and version in after:
                    after[version](conn, fresh)
                conn.execute("INSERT INTO schema_migrations (version) VALUES (?)", (version,))
