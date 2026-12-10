"""The slash commands' SQLite table (`052_slash_commands.sql`)."""

from datetime import datetime

from muxtower.infra.db import Database
from muxtower.slash.models import MAX_PER_RUNTIME, SlashCommand


class SlashCommandStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def used(self, runtime: str, command: str, text: str, at: datetime) -> None:
        """One more use of `command`, its full text now `text`; past `MAX_PER_RUNTIME`, the least used go."""
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO slash_commands (runtime, command, uses, text, last_used) VALUES (?, ?, 1, ?, ?) "
                "ON CONFLICT (runtime, command) DO UPDATE SET uses = uses + 1, text = excluded.text, "
                "last_used = excluded.last_used",
                (runtime, command, text, at.isoformat()),
            )
            conn.execute(
                "DELETE FROM slash_commands WHERE runtime = ? AND command NOT IN (SELECT command FROM slash_commands "
                "WHERE runtime = ? ORDER BY uses DESC, last_used DESC LIMIT ?)",
                (runtime, runtime, MAX_PER_RUNTIME),
            )

    def ranked(self, runtime: str, min_uses: int) -> list[SlashCommand]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT runtime, command, uses, text, last_used FROM slash_commands WHERE runtime = ? AND uses >= ? "
                "ORDER BY uses DESC, last_used DESC, command",
                (runtime, min_uses),
            ).fetchall()
        return [SlashCommand.model_validate(dict(r)) for r in rows]

    def forget(self, runtime: str, command: str) -> bool:
        with self.db.connect() as conn:
            cur = conn.execute("DELETE FROM slash_commands WHERE runtime = ? AND command = ?", (runtime, command))
        return cur.rowcount > 0
