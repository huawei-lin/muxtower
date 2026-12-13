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
        with self.db.connect() as conn:
            cursor = conn.execute(
                f"""INSERT OR {"REPLACE" if replace else "IGNORE"} INTO archived_sessions
                   (session_id, remote_id, session, transcript, items, archived_at, relaunch)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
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
