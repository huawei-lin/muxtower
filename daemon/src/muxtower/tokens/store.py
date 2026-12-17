"""The token usage tables (`053_token_usage.sql`): each response once per log it is in, and how far each log
was read. A response read again (a log read from its start, a line that repeats it) keeps its largest numbers:
a response's lines only grow while it streams, and the same snapshot read again is the same."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from muxtower.infra.db import Database
from muxtower.tokens.readers import Response

DISTINCT = (  # each response of the session once, however many of its logs hold it: its first sight
    "SELECT response_id, MIN(at) AS at, MAX(model) AS model, MAX(input) AS input, MAX(cache_read) AS cache_read, "
    "MAX(cache_write) AS cache_write, MAX(output) AS output, MAX(cost) AS cost FROM token_responses "
    "WHERE session_id = ? "
)


CHUNK = 500  # responses written in one transaction


@dataclass
class LogRead:
    path: str
    thread: str
    file_id: str
    offset: int
    state: dict[str, Any]
    read_at: datetime


@dataclass
class Row:
    at: datetime
    model: str | None
    input: int
    cache_read: int
    cache_write: int
    output: int
    cost: float | None = None  # what the agent recorded for it, if it did


def _row(r: Any) -> Row:
    return Row(datetime.fromisoformat(r["at"]), r["model"], r["input"], r["cache_read"], r["cache_write"], r["output"],
               r["cost"])  # fmt: skip


class TokenStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def logs(self, session_id: str) -> list[LogRead]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT path, thread, file_id, offset, state, read_at FROM token_logs WHERE session_id = ? "
                "ORDER BY read_at",
                (session_id,),
            ).fetchall()
        return [
            LogRead(r["path"], r["thread"], r["file_id"], r["offset"], json.loads(r["state"] or "{}"),
                    datetime.fromisoformat(r["read_at"]))
            for r in rows
        ]  # fmt: skip

    def save(self, session_id: str, log: LogRead, responses: list[Response]) -> None:
        """What one read of a log found, in transactions of at most CHUNK responses (the database's lock is held
        for one at a time), and how far it got with the last: a read cut short is read again, and a response read
        again keeps its largest numbers, so nothing counts twice."""
        rows = [
            (session_id, log.thread, r.id, r.at.astimezone(UTC).isoformat(), r.model, r.input, r.cache_read,
             r.cache_write, r.output, r.cost)
            for r in responses
        ]  # fmt: skip
        for start in range(0, max(len(rows), 1), CHUNK):
            self._save(session_id, log, rows[start : start + CHUNK], last=start + CHUNK >= len(rows))

    def _save(self, session_id: str, log: LogRead, rows: list[tuple[Any, ...]], last: bool) -> None:
        with self.db.connect() as conn:
            conn.executemany(
                "INSERT INTO token_responses (session_id, thread, response_id, at, model, input, cache_read, "
                "cache_write, output, cost) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (session_id, thread, response_id) DO UPDATE SET model = COALESCE(excluded.model, model), "
                "input = MAX(input, excluded.input), cache_read = MAX(cache_read, excluded.cache_read), "
                "cache_write = MAX(cache_write, excluded.cache_write), output = MAX(output, excluded.output), "
                "cost = COALESCE(excluded.cost, cost)",
                rows,
            )
            if not last:
                return
            conn.execute(
                "INSERT INTO token_logs (session_id, path, thread, file_id, offset, state, read_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (session_id, path) DO UPDATE SET "
                "thread = excluded.thread, file_id = excluded.file_id, offset = excluded.offset, "
                "state = excluded.state, read_at = excluded.read_at",
                (session_id, log.path, log.thread, log.file_id, log.offset, json.dumps(log.state),
                 log.read_at.astimezone(UTC).isoformat()),
            )  # fmt: skip

    def responses(self, session_id: str, thread: str | None = None) -> list[Row]:
        """Each response once, oldest first: the session's, or those one thread's log holds."""
        with self.db.connect() as conn:
            if thread is None:
                rows = conn.execute(DISTINCT + "GROUP BY response_id ORDER BY at", (session_id,)).fetchall()
            else:
                rows = conn.execute(
                    "SELECT at, model, input, cache_read, cache_write, output, cost FROM token_responses "
                    "WHERE session_id = ? AND thread = ? ORDER BY at",
                    (session_id, thread),
                ).fetchall()
        return [_row(r) for r in rows]

    def peaks(self, session_id: str) -> dict[str, int]:
        """Each model's largest request (uncached input + cache read + cache write) of the session, every thread."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT model, MAX(input + cache_read + cache_write) AS peak FROM token_responses "
                "WHERE session_id = ? AND model IS NOT NULL GROUP BY model",
                (session_id,),
            ).fetchall()
        return {r["model"]: r["peak"] for r in rows}

    def first_turn(self, session_id: str) -> tuple[int, datetime] | None:
        """Its latest conversation's first response: that request's input, and when."""
        with self.db.connect() as conn:
            row = conn.execute(  # SQLite: with MIN(), the other columns are of the row that has it
                "SELECT MIN(at) AS at, input + cache_read + cache_write AS tokens FROM token_responses "
                "WHERE session_id = ? GROUP BY thread ORDER BY at DESC LIMIT 1",
                (session_id,),
            ).fetchone()
        return (row["tokens"], datetime.fromisoformat(row["at"])) if row and row["tokens"] else None

    def sessions(self) -> set[str]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT session_id FROM token_logs UNION SELECT session_id FROM token_responses")
            return {r["session_id"] for r in rows.fetchall()}

    def forget(self, session_id: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM token_responses WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM token_logs WHERE session_id = ?", (session_id,))
