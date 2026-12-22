from muxtower.infra.db import Database
from muxtower.terminal.ports import StoredTyped


class SqliteTypedInputs:
    def __init__(self, db: Database) -> None:
        self.db = db

    def load(self) -> list[StoredTyped]:
        with self.db.connect() as conn:
            return [StoredTyped(**dict(row)) for row in conn.execute("SELECT * FROM typed_inputs")]

    def save(self, row: StoredTyped) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO typed_inputs"
                " (session_id, socket, pane_id, digest, lines, chars, images, token, id, pushes)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row.session_id, row.socket, row.pane_id, row.digest, row.lines, row.chars, row.images, row.token,
                    row.id, row.pushes,
                ),
            )  # fmt: skip

    def drop(self, session_id: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM typed_inputs WHERE session_id = ?", (session_id,))
