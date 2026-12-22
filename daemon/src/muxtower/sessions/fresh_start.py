"""Fresh start: a session's agent starts an empty conversation in place (its runtime's `clear_command`, Claude Code's
/clear), then is told who it is (the handover). Same muxtower session, id, role, project and pane: only the agent's
conversation is new, so its next message does not resend (and rewrite to the cache) a long context. Requested by
the owner or a teammate in the same project. A teammate's headed prompt follows the handover.

Only while it is idle at an empty input box, with no prompt, not held in `resuming` (`recovery/`), and not already
starting fresh. A row in `fresh_starts` is written before the command is typed, and is the only record that one
is under way: while it is there nothing else is typed into the session (the owner's messages and typed answers get
409, a team task waits, a rename waits).

Taken effect: a SessionStart hook received after the command was typed, whose `source` is one of the runtime's
`cleared_sources` and whose conversation id differs from the session's agent id when it was typed (the baseline,
kept in the row: never the hook's previous one, unknown after a restart). A compaction's or a resume's SessionStart
goes on the same conversation, and is never one. The row moves to `handing_over` once (compare-and-set), so a
repeated hook sends nothing twice. Then, within IDLE_SECONDS, once it is idle at an empty box, the handover is typed
and the row deleted. No signal within SIGNAL_SECONDS, or never ready: the row is deleted, nothing more is sent, and
the owner is told (`fresh_start_failed:<id>` on the bus: a push). The hub also sends the requester a task back.

A restart mid-way: each row is settled when the daemon starts (`settle`). The agent id changed meanwhile (or the
row was handing over): the handover goes as above, its wait counted from now. Unchanged past the signal's time: a
SessionStart that came while the daemon was down is lost, so whether it cleared cannot be told: dropped, said so.

The handover is the owner's setting (`fresh_start.message`, by default DEFAULT_MESSAGE), one sentence a line. The
hub fills in the role (`with_role`: teams are the hub's); the daemon that runs the pane fills in where its earlier
conversation is and drops what does not apply (`finish`), and sends it as one line."""

import asyncio
import logging
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from muxtower.config import DEFAULT_FRESH_START_MESSAGE
from muxtower.errors import BoxTaken, Conflict, NotFound
from muxtower.infra.db import Database
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import FreshStartPhase
from muxtower.sessions.transcript_formats import agent_id_of
from muxtower.teams.heads import MESSAGE
from muxtower.terminal.models import SendInput

if TYPE_CHECKING:
    from muxtower.hooks.events import HookEvent
    from muxtower.sessions.service import SessionService

logger = logging.getLogger("muxtower.fresh_start")

SENDER_TTL = timedelta(minutes=5)  # covers both waits and time for a node to report the failure
SIGNAL_SECONDS = 30.0  # from typing the command to its SessionStart
IDLE_SECONDS = 120.0  # from the new conversation to idle at an empty box, for the handover
UNDER_WAY = "a fresh start of this session is under way: wait for its handover"
TEAM_TOOLS = ("my_team", "read_playbook")  # a line naming one is left out where muxtower's tools cannot be called
PLAYBOOK_TOOL = "read_playbook"  # a line naming it is left out where the session's project has no playbook

DEFAULT_MESSAGE = DEFAULT_FRESH_START_MESSAGE  # the setting's (`config.py`)


def with_role(template: str, role: str | None) -> str:
    """The hub's part: `{role}` filled in, or each line holding it left out when the session has none."""
    lines = template.splitlines()
    if role and role.strip():
        return "\n".join(line.replace("{role}", " ".join(role.split())) for line in lines)
    return "\n".join(line for line in lines if "{role}" not in line)


def without_playbook(text: str) -> str:
    """The hub's part too, where it knows the session's project has no playbook: the lines sending it there left out."""
    return "\n".join(line for line in text.splitlines() if PLAYBOOK_TOOL not in line)


def finish(text: str, previous: str | None, team_tools: bool) -> str:
    """The pane's daemon's part: `{previous}` filled in (its lines left out when not known), the lines naming
    muxtower's tools left out where they cannot be called, and the rest as one line: a newline could send it early."""
    # A teammate's headed words are literal, never template lines.
    text, separator, prompt = text.partition("\n" + MESSAGE + " ")
    kept = []
    for line in text.splitlines():
        if "{previous}" in line:
            if not previous:
                continue
            line = line.replace("{previous}", previous)
        if not team_tools and any(tool in line for tool in TEAM_TOOLS):
            continue
        if line.strip():
            kept.append(" ".join(line.split()))
    if separator:
        kept.append(MESSAGE + " " + " ".join(prompt.split()))
    return " ".join(kept)


@dataclass(frozen=True)
class Row:
    session_id: str
    typed_at: datetime
    baseline: str | None  # its agent id when the command was typed
    previous: str | None  # where that conversation is: named in the handover
    message: str  # the handover, as it will be sent
    phase: FreshStartPhase
    changed_at: datetime


class FreshStartRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def remember_sender(self, sid: str, sender: str | None, now: datetime) -> None:
        """The latest accepted or unconfirmed start per target on the hub. An owner's start supersedes a teammate's."""
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM fresh_senders WHERE target = ?", (sid,))
            if sender:
                conn.execute(
                    "INSERT INTO fresh_senders(target, sender, requested_at) VALUES (?, ?, ?)",
                    (sid, sender, now.isoformat()),
                )

    def take_sender(self, sid: str, now: datetime) -> str | None:
        with self.db.transaction() as conn:
            row = conn.execute(
                "DELETE FROM fresh_senders WHERE target = ? RETURNING sender, requested_at", (sid,)
            ).fetchone()
            return str(row[0]) if row and now - datetime.fromisoformat(row[1]) <= SENDER_TTL else None

    def list(self) -> list[Row]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM fresh_starts ORDER BY typed_at").fetchall()
        return [
            Row(r["session_id"], datetime.fromisoformat(r["typed_at"]), r["baseline_agent_id"], r["previous_path"],
                r["message"], FreshStartPhase(r["phase"]), datetime.fromisoformat(r["changed_at"]))
            for r in rows
        ]  # fmt: skip

    def insert(self, row: Row) -> bool:
        """False when one is already under way for the session."""
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO fresh_starts (session_id, typed_at, baseline_agent_id, previous_path, message, "
                "phase, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (row.session_id, row.typed_at.isoformat(), row.baseline, row.previous, row.message, row.phase.value,
                 row.changed_at.isoformat()),
            )  # fmt: skip
            return cur.rowcount == 1

    def handing_over(self, session_id: str, at: datetime) -> bool:
        """Compare-and-set: only the caller that moved it from `clearing` goes on."""
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE fresh_starts SET phase = ?, changed_at = ? WHERE session_id = ? AND phase = ?",
                (FreshStartPhase.HANDING_OVER.value, at.isoformat(), session_id, FreshStartPhase.CLEARING.value),
            )
            return cur.rowcount == 1

    def restart_wait(self, session_id: str, at: datetime) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE fresh_starts SET changed_at = ? WHERE session_id = ?", (at.isoformat(), session_id))

    def delete(self, session_id: str) -> bool:
        with self.db.connect() as conn:
            return conn.execute("DELETE FROM fresh_starts WHERE session_id = ?", (session_id,)).rowcount == 1


def _now() -> datetime:
    return datetime.now(UTC)


class FreshStarts:
    def __init__(
        self, repo: FreshStartRepository, sessions: "SessionService", publish: Callable[[str, Any], None],
        clock: Callable[[], datetime] = _now,
    ) -> None:  # fmt: skip
        self.repo = repo
        self.sessions = sessions
        self.publish = publish
        self.clock = clock
        self._lock = threading.Lock()  # one tick or start at a time; the rows say what is under way
        self._rows: dict[str, Row] = {row.session_id: row for row in repo.list()}  # the table, as last written here
        # Wired by the app: typing into a pane whatever a fresh start lets through (`SessionDirectory.send_input`),
        # whether its input box holds text, and the sessions held while started again.
        self.send: Callable[[str, SendInput], None] = lambda _sid, _body: None
        self.box_taken: Callable[[str], bool] = lambda _sid: False
        self.resuming: Callable[[], Iterable[str]] = lambda: ()

    # --- what is under way ----------------------------------------------------------------------------------------

    def phase(self, session_id: str) -> FreshStartPhase | None:
        row = self._rows.get(session_id)
        return row.phase if row else None

    def offered(self, record: Any) -> bool:
        """Whether its runtime and pane can start fresh (`Capabilities.fresh_start`)."""
        runtime = self.sessions.runtime_of(record)
        return bool(
            runtime and runtime.config.clear_command and runtime.config.cleared_sources and record.hook_token_hash
        )

    # --- starting fresh ---------------------------------------------------------------------------------------

    def preview(self, session_id: str, message: str) -> str:
        """The handover as it would be sent now; Conflict (why) when it cannot start fresh now."""
        record = self._refusal(session_id)
        return finish(message, self.sessions.transcript_of(session_id), self.team_tools(record))

    def start(self, session_id: str, message: str) -> str:
        """Blocking. Types its clear command, the row written first; the handover follows (`tick`)."""
        with self._lock:
            record = self._refusal(session_id)
            runtime = self.sessions.runtime_of(record)
            assert runtime is not None and runtime.config.clear_command
            previous = self.sessions.transcript_of(session_id)
            text = finish(message, previous, self.team_tools(record))
            now = self.clock()
            row = Row(session_id, now, record.agent_id, previous, text, FreshStartPhase.CLEARING, now)
            if not self.repo.insert(row):
                raise Conflict(UNDER_WAY)
            self._rows[session_id] = row
            try:
                self.send(session_id, SendInput(text=runtime.config.clear_command, enter=True))
            except Exception:
                self._drop(session_id)
                raise
            logger.info("session %s: starting fresh (%s typed)", session_id, runtime.config.clear_command)
            self.publish("sessions", None)
            return text

    def team_tools(self, record: Any) -> bool:
        """Whether the session can call muxtower's MCP tools: muxtower wired them in when it started it (`launch`:
        hooks on, and its options brought no MCP server of their own)."""
        from muxtower.sessions.service import brings_mcp

        runtime = self.sessions.runtime_of(record)
        if runtime is None or record.hook_token_hash is None:
            return False
        if record.launch_args and brings_mcp(record.launch_args):
            return False
        return bool(runtime.config.hooks or runtime.config.mcp_env)

    def _refusal(self, session_id: str) -> Any:
        """Its record, if it can start fresh now; else Conflict saying why (NotFound: no such session here)."""
        record = self.sessions.repo.get(session_id)
        if record is None:
            raise NotFound("unknown session")
        if session_id in self._rows:
            raise Conflict(UNDER_WAY)
        if not self.offered(record):
            raise Conflict("this session cannot start fresh from muxtower")
        if record.agent_id is None:  # no conversation known: nothing to clear, and no baseline to tell a new one by
            raise Conflict("nothing to clear yet: its agent has no conversation muxtower knows of")
        if record.interrupted_at:
            raise Conflict("this session is interrupted: start it again first")
        if session_id in set(self.resuming()):
            raise Conflict("this session is starting again: try once it runs")
        session = self.sessions.view(record)
        if session.on_prompt:
            raise Conflict("it waits on a prompt: answer it first")
        if session.state not in (AgentState.IDLE, AgentState.ERROR):  # its last turn failed: between turns too
            raise Conflict("it is at work: start fresh once it is idle")
        if self.box_taken(session_id):
            raise BoxTaken("its input box holds text: send or clear it first")
        return record

    # --- its taking effect ----------------------------------------------------------------------------------------

    def session_started(self, session_id: str, event: "HookEvent") -> None:
        """A SessionStart hook of the session, just received: the clear taking effect, if it is one."""
        row = self._rows.get(session_id)
        if row is None or row.phase != FreshStartPhase.CLEARING or self.clock() <= row.typed_at:
            return
        record = self.sessions.repo.get(session_id)
        runtime = self.sessions.runtime_of(record) if record else None
        if runtime is None or event.source not in runtime.config.cleared_sources:
            return  # a compaction's, a resume's: the same conversation goes on
        key = self.sessions.transcript_key(record.runtime) if record else None
        started = event.session_id or agent_id_of(event.transcript_path, key)
        if not started or started == row.baseline:
            return
        self._handing_over(row)

    def _handing_over(self, row: Row) -> None:
        now = self.clock()
        if self.repo.handing_over(row.session_id, now):
            self._rows[row.session_id] = replace(row, phase=FreshStartPhase.HANDING_OVER, changed_at=now)
            logger.info("session %s: its new conversation started", row.session_id)
            self.publish("sessions", None)

    def settle(self) -> None:
        """Blocking. At startup: each row left by the daemon before decided (the module's docstring)."""
        now = self.clock()
        with self._lock:
            self._rows = {row.session_id: row for row in self.repo.list()}
            for row in list(self._rows.values()):
                record = self.sessions.repo.get(row.session_id)
                if record is not None and row.phase == FreshStartPhase.CLEARING and record.agent_id != row.baseline:
                    self._handing_over(row)
                    row = self._rows[row.session_id]
                if row.phase == FreshStartPhase.HANDING_OVER:  # its wait counts from now
                    self.repo.restart_wait(row.session_id, now)
                    self._rows[row.session_id] = replace(row, changed_at=now)
        self.tick()

    def tick(self) -> None:
        """Blocking. Each fresh start under way, a step on: its signal waited for, or its handover sent."""
        with self._lock:
            for row in list(self._rows.values()):
                try:
                    self._step(row)
                except Exception:  # one session's must not stop the others
                    logger.exception("fresh start of session %s", row.session_id)

    def _step(self, row: Row) -> None:
        """One fresh start a step on. Its row goes only after the handover is typed, so a handover is never lost:
        a crash between the send and `_drop` (milliseconds) leaves the row, and the restart may type it once
        more. Never lost is chosen over never twice: a repeated handover is harmless, a missing one is not."""
        now = self.clock()
        record = self.sessions.repo.get(row.session_id)
        if record is None or record.interrupted_at:
            self._fail(row, "it ended before its handover: nothing was sent")
            return
        if row.phase == FreshStartPhase.CLEARING:
            if record.agent_id != row.baseline:  # its new conversation seen without the hook (a log written)
                self._handing_over(row)
            elif (now - row.typed_at).total_seconds() > SIGNAL_SECONDS:
                self._fail(row, "it did not show a new conversation in time: it may have been cleared; nothing was "
                                "sent")  # fmt: skip
            return
        if (now - row.changed_at).total_seconds() > IDLE_SECONDS:
            self._fail(row, "its conversation was cleared, but it was not ready for its handover: nothing was sent")
            return
        session = self.sessions.view(record)
        if session.state != AgentState.IDLE or session.needs_attention or session.pending is not None:
            return
        try:
            # The prompt alone can fill SendInput's public limit. The daemon adds the head and handover.
            self.send(row.session_id, SendInput.model_construct(text=row.message, enter=True))
        except BoxTaken:
            return  # its box holds text: later, within the bound
        self._drop(row.session_id)
        logger.info("session %s: started fresh, handover sent", row.session_id)

    def _fail(self, row: Row, why: str) -> None:
        self._drop(row.session_id)
        logger.warning("session %s: fresh start failed: %s", row.session_id, why)
        self.publish(f"fresh_start_failed:{row.session_id}", why)

    def _drop(self, session_id: str) -> None:
        self.repo.delete(session_id)
        self._rows.pop(session_id, None)
        self.publish("sessions", None)

    async def run_loop(self, every: float = 1.0) -> None:
        """Each row left by the daemon before settled, then each under way stepped on every `every` seconds."""
        await asyncio.to_thread(self.settle)
        while True:
            await asyncio.sleep(every)
            if self._rows:
                await asyncio.to_thread(self.tick)
