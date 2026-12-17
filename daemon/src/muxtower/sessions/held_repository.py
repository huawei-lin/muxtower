from datetime import datetime

from muxtower.infra.db import Database
from muxtower.sessions.held import HeldInput, HeldState
from muxtower.sessions.models import UnsentInput
from muxtower.terminal.models import SendInput


class SqliteHeldInputs:
    def __init__(self, db: Database) -> None:
        self.db = db

    def load(self) -> dict[str, HeldState]:
        found: dict[str, HeldState] = {}
        with self.db.connect() as conn:
            for row in conn.execute("SELECT * FROM held_inputs ORDER BY session_id, position"):
                body = SendInput.model_validate_json(row["body"])
                state = found.setdefault(row["session_id"], HeldState())
                state.items.append((row["id"], HeldInput(body, bool(row["automatic"]))))
            for row in conn.execute("SELECT * FROM held_input_sessions"):
                state = found.setdefault(row["session_id"], HeldState())
                state.login = bool(row["login"])
                state.login_notice = row["login_notice"]
                if row["unsent_id"] and row["unsent_body"]:
                    at = datetime.fromisoformat(row["unsent_at"])
                    unsent = UnsentInput(id=row["unsent_id"], at=at)
                    state.unsent = (unsent, SendInput.model_validate_json(row["unsent_body"]))
        return found

    def save(self, session_id: str, state: HeldState) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM held_inputs WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM held_input_sessions WHERE session_id = ?", (session_id,))
            conn.executemany(
                "INSERT INTO held_inputs (session_id, position, id, body, automatic) VALUES (?, ?, ?, ?, ?)",
                [
                    (session_id, position, key, item.body.model_dump_json(), int(item.deliver_after))
                    for position, (key, item) in enumerate(state.items)
                ],
            )
            if state.login or state.login_notice or state.unsent:
                unsent, body = state.unsent or (None, None)
                conn.execute(
                    "INSERT INTO held_input_sessions (session_id, login, login_notice, unsent_id, unsent_at,"
                    " unsent_body) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        session_id,
                        int(state.login),
                        state.login_notice,
                        unsent.id if unsent else None,
                        unsent.at.isoformat() if unsent else None,
                        body.model_dump_json() if body else None,
                    ),
                )
