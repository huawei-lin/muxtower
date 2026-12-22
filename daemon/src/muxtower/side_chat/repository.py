"""SQLite store for per-session side chat history."""

from datetime import datetime

from muxtower.infra.db import Database
from muxtower.side_chat.models import SideChatMessage, SideChatRole


class SqliteSideChatStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list(self, session_id: str, thread: str) -> list[SideChatMessage]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, role, content, quote, created_at FROM side_chat_messages "
                # '': kept from before history was kept per thread; it stays with its session.
                "WHERE session_id = ? AND thread IN ('', ?) ORDER BY created_at ASC, rowid ASC",
                (session_id, thread),
            ).fetchall()
        return [
            SideChatMessage(
                id=row["id"],
                role=SideChatRole(row["role"]),
                content=row["content"],
                quote=row["quote"],
                created_at=datetime.fromisoformat(row["created_at"]),
            )
            for row in rows
        ]

    def append(self, session_id: str, thread: str, pair: tuple[SideChatMessage, SideChatMessage]) -> None:
        with self.db.transaction() as conn:
            conn.executemany(
                "INSERT INTO side_chat_messages (id, session_id, thread, role, content, quote, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(m.id, session_id, thread, m.role.value, m.content, m.quote, m.created_at.isoformat()) for m in pair],
            )
            conn.execute(
                "DELETE FROM side_chat_messages WHERE session_id = ? AND thread <> '' AND rowid NOT IN "
                "(SELECT rowid FROM side_chat_messages WHERE session_id = ? AND thread = ? "
                "ORDER BY rowid DESC LIMIT 40)",
                (session_id, session_id, thread),
            )

    def clear(self, session_id: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM side_chat_messages WHERE session_id = ?", (session_id,))
