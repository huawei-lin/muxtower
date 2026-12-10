"""The slash commands' SQLite table (`052_slash_commands.sql`)."""

from datetime import datetime

from muxtower.infra.db import Database
from muxtower.slash.models import MAX_PER_RUNTIME, SlashCommand


class SlashCommandStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def used(self, runtime: str, command: str, text: str, digest: str | None, at: datetime) -> None:
        """One more use of `command`. With an argument (`digest`: the sha256 of its full `text`), `text` is offered
        only when it is the candidate already (the same full text sent before): else it becomes the candidate,
        as a digest, and what is offered stays. A new command is offered bare. Past `MAX_PER_RUNTIME`, the least
        used go."""
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO slash_commands (runtime, command, uses, text, candidate, last_used) "
                "VALUES (:runtime, :command, 1, :bare, :digest, :at) "
                "ON CONFLICT (runtime, command) DO UPDATE SET uses = uses + 1, last_used = excluded.last_used, "
                "text = CASE WHEN :digest IS NOT NULL AND candidate = :digest THEN :text ELSE text END, "
                "candidate = COALESCE(:digest, candidate)",
                {
                    "runtime": runtime, "command": command, "bare": f"/{command}", "digest": digest,
                    "text": text, "at": at.isoformat(),
                },
            )  # fmt: skip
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
