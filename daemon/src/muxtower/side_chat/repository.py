"""SQLite store for per-session side chat history."""

from datetime import datetime

from muxtower.infra.db import Database
from muxtower.side_chat.models import SideChatMessage, SideChatRole


class SqliteSideChatStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list(self, session_id: str) -> list[SideChatMessage]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, role, content, quote, created_at FROM side_chat_messages "
                "WHERE session_id = ? ORDER BY created_at ASC, rowid ASC",
                (session_id,),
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

    def append(self, session_id: str, message: SideChatMessage) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO side_chat_messages (id, session_id, role, content, quote, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    message.id,
                    session_id,
                    message.role.value,
                    message.content,
                    message.quote,
                    message.created_at.isoformat(),
                ),
            )

    def clear(self, session_id: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM side_chat_messages WHERE session_id = ?", (session_id,))
