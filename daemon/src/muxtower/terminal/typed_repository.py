import sqlite3
from datetime import datetime

from muxtower.infra.db import Database
from muxtower.terminal.ports import StoredTyped


def _row(r: sqlite3.Row) -> StoredTyped:
    return StoredTyped(
        session_id=r["session_id"],
        socket=r["socket"],
        pane_id=r["pane_id"],
        digest=r["digest"],
        lines=r["lines"],
        chars=r["chars"],
        images=r["images"],
        token=r["token"],
        id=r["id"],
        pushes=r["pushes"],
        known=bool(r["known"]),
        unsent_at=datetime.fromisoformat(r["unsent_at"]) if r["unsent_at"] else None,
    )


class SqliteTypedInputs:
    def __init__(self, db: Database) -> None:
        self.db = db

    def load(self) -> list[StoredTyped]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT session_id, socket, pane_id, digest, lines, chars, images, token, id, pushes, known, unsent_at"
                " FROM typed_inputs"
            ).fetchall()
        return [_row(r) for r in rows]

    def save(self, row: StoredTyped) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO typed_inputs"
                " (session_id, socket, pane_id, digest, lines, chars, images, token, id, pushes, known, unsent_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row.session_id, row.socket, row.pane_id, row.digest, row.lines, row.chars, row.images, row.token,
                    row.id, row.pushes, int(row.known), row.unsent_at.isoformat() if row.unsent_at else None,
                ),
            )  # fmt: skip

    def drop(self, session_id: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM typed_inputs WHERE session_id = ?", (session_id,))
