import builtins
import json
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime

from muxtower.agents.account_models import AccountBinding
from muxtower.infra.db import Database
from muxtower.sessions.ports import SessionRecord, SessionSource
from muxtower.terminal.ports import PaneRef

# The last finished turn is also evidence on older installations and for sessions without hooks.
_SELECT = """SELECT sessions.*, session_marks.finished_at FROM sessions
             LEFT JOIN session_marks ON session_marks.session_id = sessions.id"""


def _stamp(at: datetime) -> str:
    # Fixed width and zone for the atomic comparison, including within one second.
    return at.astimezone(UTC).isoformat(timespec="microseconds")


def _record(row: sqlite3.Row) -> SessionRecord:
    created = datetime.fromisoformat(row["created_at"])
    activity = datetime.fromisoformat(row["activity_at"]) if row["activity_at"] else None
    if row["finished_at"]:
        activity = max(activity or created, datetime.fromisoformat(row["finished_at"]))
    return SessionRecord(
        id=row["id"],
        name=row["name"],
        runtime=row["runtime"],
        cwd=row["cwd"],
        source=SessionSource(row["source"]),
        pane=PaneRef(socket=row["socket"], pane_id=row["pane_id"]),
        tmux_session=row["tmux_session"],
        hook_token_hash=row["hook_token_hash"],
        auto_approve=bool(row["auto_approve"]),
        created_at=created,
        named=bool(row["named"]),
        named_at=datetime.fromisoformat(row["named_at"]) if row["named_at"] else None,
        agent_name=row["agent_name"],
        agent_name_at=datetime.fromisoformat(row["agent_name_at"]) if row["agent_name_at"] else None,
        launch_args=json.loads(row["launch_args"]) if row["launch_args"] else None,
        agent_id=row["agent_id"],
        server_id=row["server_id"],
        activity_at=activity,
        account=AccountBinding.model_validate_json(row["account_binding"]) if row["account_binding"] else None,
        launch_home=row["launch_home"],
        sleeping=bool(row["sleeping"]),
        interrupted_at=datetime.fromisoformat(row["interrupted_at"]) if row["interrupted_at"] else None,
        last_active_at=datetime.fromisoformat(row["last_active_at"]) if row["last_active_at"] else None,
        interrupted_busy=bool(row["interrupted_busy"]),
        conversed_at=datetime.fromisoformat(row["conversed_at"]) if row["conversed_at"] else None,
        fork_of=row["fork_of"],
        fork_source_id=row["fork_source_id"],
    )


class SqliteSessionRepository:
    def __init__(self, db: Database) -> None:
        self.db = db
        # `remote_ids()` as last read, until one is noted: the session list asks each time, for hundreds. Read and
        # changed under the database's lock.
        self._remote_ids: dict[str, str] | None = None

    def list(self) -> list[SessionRecord]:
        with self.db.connect() as conn:
            return [_record(r) for r in conn.execute(_SELECT + " ORDER BY created_at")]

    def get(self, session_id: str) -> SessionRecord | None:
        with self.db.connect() as conn:
            row = conn.execute(_SELECT + " WHERE sessions.id = ?", (session_id,)).fetchone()
            return _record(row) if row else None

    def upsert(self, r: SessionRecord) -> None:
        """Adds it, or (the same id) replaces what can change: also its pane, token and source, for a session
        started again under its own id after a restart."""
        with self.db.connect() as conn:
            conn.execute(
                """INSERT INTO sessions (id, name, runtime, cwd, source, socket, tmux_session, pane_id,
                                         hook_token_hash, auto_approve, created_at, named, launch_args, agent_id,
                                         server_id, sleeping, interrupted_at, last_active_at, interrupted_busy,
                                         named_at, agent_name, agent_name_at, account_binding, launch_home,
                                         activity_at, fork_of, fork_source_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET name = excluded.name, runtime = excluded.runtime,
                       cwd = excluded.cwd, source = excluded.source, socket = excluded.socket,
                       tmux_session = excluded.tmux_session, pane_id = excluded.pane_id,
                       hook_token_hash = excluded.hook_token_hash, auto_approve = excluded.auto_approve,
                       named = excluded.named, launch_args = excluded.launch_args, agent_id = excluded.agent_id,
                       sleeping = excluded.sleeping,
                       server_id = excluded.server_id, interrupted_at = excluded.interrupted_at,
                       last_active_at = excluded.last_active_at, interrupted_busy = excluded.interrupted_busy,
                       named_at = excluded.named_at, agent_name = excluded.agent_name,
                       agent_name_at = excluded.agent_name_at, account_binding = excluded.account_binding,
                       launch_home = excluded.launch_home, fork_of = excluded.fork_of,
                       fork_source_id = excluded.fork_source_id""",
                (
                    r.id, r.name, r.runtime, r.cwd, r.source.value, r.pane.socket, r.tmux_session,
                    r.pane.pane_id, r.hook_token_hash, int(r.auto_approve), r.created_at.isoformat(), int(r.named),
                    json.dumps(r.launch_args) if r.launch_args is not None else None, r.agent_id, r.server_id,
                    int(r.sleeping),
                    r.interrupted_at.isoformat() if r.interrupted_at else None,
                    r.last_active_at.isoformat() if r.last_active_at else None, int(r.interrupted_busy),
                    r.named_at.isoformat() if r.named_at else None, r.agent_name,
                    r.agent_name_at.isoformat() if r.agent_name_at else None,
                    r.account.model_dump_json() if r.account else None, r.launch_home,
                    _stamp(r.activity_at) if r.activity_at else None, r.fork_of, r.fork_source_id,
                ),
            )  # fmt: skip

    def save_hook_state(self, session_id: str, state: str | None, at: datetime | None = None) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """UPDATE sessions SET hook_state = :state,
                       activity_at = CASE WHEN :at > coalesce(activity_at, created_at) THEN :at ELSE activity_at END
                   WHERE id = :id""",
                {"state": state, "at": _stamp(at) if at else None, "id": session_id},
            )

    def screen_activity(self, session_id: str, at: datetime) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE sessions SET activity_at = :at WHERE id = :id AND :at > coalesce(activity_at, created_at)",
                {"at": _stamp(at), "id": session_id},
            )

    def load_hook_state(self, session_id: str) -> str | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT hook_state FROM sessions WHERE id = ?", (session_id,)).fetchone()
            return row["hook_state"] if row else None

    def delete(self, session_id: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            # Its Remote Control sessions stay its: once it has ended, they are archived (`ended_bridges.py`).

    def note_remote_ids(self, session_id: str, remote_ids: Iterable[str]) -> None:
        """Remote Control sessions this session's agent ran (or runs): each is this session's from now on."""
        at = datetime.now(UTC).isoformat()
        with self.db.connect() as conn:
            self._remote_ids = None
            conn.executemany(
                """INSERT INTO session_remote_ids (remote_id, session_id, seen_at) VALUES (?, ?, ?)
                   ON CONFLICT(remote_id) DO UPDATE SET session_id = excluded.session_id, seen_at = excluded.seen_at""",
                [(r, session_id, at) for r in remote_ids],
            )

    def remote_ids(self) -> dict[str, str]:
        """Every Remote Control session a session's agent has run, to that session (the caller's own copy)."""
        with self.db.connect() as conn:
            if self._remote_ids is not None:
                return dict(self._remote_ids)
            rows = conn.execute("SELECT remote_id, session_id FROM session_remote_ids")
            found = {row["remote_id"]: row["session_id"] for row in rows}
            if not self.db.in_transaction:  # else what was read may yet be rolled back
                self._remote_ids = dict(found)
            return found

    def note_conversed(self, session_id: str, at: datetime) -> None:
        """Its agent got past its trust dialog (`SessionRecord.conversed_at`): kept from the first time on."""
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE sessions SET conversed_at = ? WHERE id = ? AND conversed_at IS NULL",
                (at.isoformat(), session_id),
            )

    def note_activity(self, session_id: str, at: datetime) -> None:
        """Last real activity (`SessionRecord.last_active_at`): preserved across daemon restarts and recovery."""
        with self.db.connect() as conn:
            conn.execute("UPDATE sessions SET last_active_at = ? WHERE id = ?", (at.isoformat(), session_id))

    def set_interrupted_busy(self, session_id: str, busy: bool) -> None:
        """Whether this session still waits to auto-continue work interrupted by a restart."""
        with self.db.connect() as conn:
            conn.execute("UPDATE sessions SET interrupted_busy = ? WHERE id = ?", (int(busy), session_id))

    def note_agent_ids(self, session_id: str, agent_ids: Iterable[str]) -> None:
        """The agent's own conversations this session's pane showed, over its link or in its transcripts (a /clear's;
        never Remote Control's: those are `note_remote_ids`): each is this session's from now on."""
        at = datetime.now(UTC).isoformat()
        with self.db.connect() as conn:
            conn.executemany(
                """INSERT INTO session_agent_ids (agent_id, session_id, seen_at) VALUES (?, ?, ?)
                   ON CONFLICT(agent_id) DO UPDATE SET session_id = excluded.session_id, seen_at = excluded.seen_at""",
                [(a, session_id, at) for a in agent_ids if a],
            )

    def agent_ids(self) -> dict[str, str]:
        """Every agent conversation a session's pane showed (`note_agent_ids`), to that session."""
        with self.db.connect() as conn:
            return {row["agent_id"]: row["session_id"] for row in conn.execute("SELECT * FROM session_agent_ids")}

    def agent_ids_of(self, session_id: str) -> builtins.list[str]:
        """The agent's own conversations this session's pane showed over its link, oldest first."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT agent_id FROM session_agent_ids WHERE session_id = ? ORDER BY seen_at, agent_id", (session_id,)
            )
            return [row["agent_id"] for row in rows]
