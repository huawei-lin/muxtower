import sqlite3
from datetime import datetime

from muxtower.infra.db import Database
from muxtower.sessions.ports import ArchiveRecord


def _record(row: sqlite3.Row) -> ArchiveRecord:
    return ArchiveRecord(
        session_id=row["session_id"],
        remote_id=row["remote_id"],
        session=row["session"],
        transcript=row["transcript"],
        items=row["items"],
        archived_at=datetime.fromisoformat(row["archived_at"]),
        relaunch=row["relaunch"],
    )


class SqliteArchiveRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list(self) -> list[ArchiveRecord]:
        with self.db.connect() as conn:
            return [_record(r) for r in conn.execute("SELECT * FROM archived_sessions ORDER BY archived_at")]

    def add(self, record: ArchiveRecord, replace: bool = True) -> bool:
        """Whether it was written: `replace` False keeps a record already there (a newer one) instead."""
        sql = (
            """INSERT OR REPLACE INTO archived_sessions
               (session_id, remote_id, session, transcript, items, archived_at, relaunch)
               VALUES (?, ?, ?, ?, ?, ?, ?)"""
            if replace
            else """INSERT OR IGNORE INTO archived_sessions
               (session_id, remote_id, session, transcript, items, archived_at, relaunch)
               VALUES (?, ?, ?, ?, ?, ?, ?)"""
        )
        with self.db.connect() as conn:
            cursor = conn.execute(
                sql,
                (
                    record.session_id,
                    record.remote_id,
                    record.session,
                    record.transcript,
                    record.items,
                    record.archived_at.isoformat(),
                    record.relaunch,
                ),
            )
            return cursor.rowcount > 0

    def delete(self, session_id: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM archived_sessions WHERE session_id = ?", (session_id,))

    # --- started again, not yet proven (`resuming`: `recovery/service.py`) ---------------------------------------

    def take_out(self, session_id: str, started_at: datetime) -> None:
        """Its row moved out of Archived into `resuming`, in one transaction."""
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM resuming WHERE session_id = ?", (session_id,))
            conn.execute(
                "INSERT INTO resuming (session_id, started_at, remote_id, session, transcript, items, archived_at,"
                " relaunch) SELECT session_id, ?, remote_id, session, transcript, items, archived_at, relaunch"
                " FROM archived_sessions WHERE session_id = ?",
                (started_at.isoformat(), session_id),
            )
            conn.execute("DELETE FROM archived_sessions WHERE session_id = ?", (session_id,))

    def hold(self, session_id: str, started_at: datetime) -> None:
        """An interrupted one started again; one held already (an archived one interrupted since) keeps its row."""
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO resuming (session_id, started_at) VALUES (?, ?) "
                "ON CONFLICT(session_id) DO UPDATE SET started_at = excluded.started_at",
                (session_id, started_at.isoformat()),
            )

    def holds(self) -> dict[str, tuple[ArchiveRecord | None, datetime]]:
        """Each held: its archived record (None: it was interrupted), and when it was started."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM resuming").fetchall()
        return {
            r["session_id"]: (_record(r) if r["session"] is not None else None, datetime.fromisoformat(r["started_at"]))
            for r in rows
        }

    def release(self, session_id: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM resuming WHERE session_id = ?", (session_id,))
