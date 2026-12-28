"""Release an idle pane only when its own conversation is available for a later message."""

import asyncio
import logging
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from muxtower.errors import Conflict
from muxtower.matching import TIMED_OUT
from muxtower.recovery.service import RecoveryService
from muxtower.runtimes.models import AgentState, Queue
from muxtower.runtimes.spec import ANSI, Runtime
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.exits import launched
from muxtower.sessions.models import Session
from muxtower.sessions.monitor import Monitor
from muxtower.sessions.ports import SessionRecord, SessionSource

logger = logging.getLogger("muxtower.idle")
WAKE_SECONDS = 12.0


def eligible(session: Session, cutoff: datetime) -> bool:
    if session.state != AgentState.IDLE or session.queue != Queue.NONE:
        return False
    if any(
        (
            session.pane_stopped,
            session.archived_at,
            session.pending,
            session.goal,
            session.background_tasks,
            session.remote_id,
            session.role,
            session.pinned,
            session.terminal_attached,
            session.in_background,
            session.fresh_start,
            session.handoff_status == "syncing",
            session.held_inputs,
            session.unsent,
            session.unanswered,
            session.offline,
        )
    ):
        return False
    return all(
        t is None or t <= cutoff
        for t in (session.created_at, session.updated_at, session.finished_at, session.output_at)
    )


def empty_prompt(runtime: Runtime, ansi: str, cursor: tuple[int, int] | None) -> bool:
    """Check the current editor, including drafts invisible to the last hook."""
    text = ANSI.sub("", ansi)
    shown = runtime.classify(text)
    if shown.state != AgentState.IDLE or shown.box_missing or shown.menu:
        return False
    # tmux preserves tabs in earlier output. Only the current input can contain a draft.
    lines = text.split("\n")
    controls = ("\r", "\t", "\x1b")
    if runtime.sleep_empty_box is None:
        tail = "\n".join(lines[cursor[1] :]) if cursor else text
        return not any(c in tail for c in controls) and runtime.typed_text(ansi, cursor) == ""
    if cursor is None:
        return False
    # A quoted prompt earlier in the conversation must not make a draft look empty.
    y = cursor[1]
    if not 0 <= y < len(lines):
        return False
    for start in (y, y - 1):
        if start < 0:
            continue
        found = runtime.sleep_empty_box.search("\n".join(lines[start:]))
        if found is not None and found is not TIMED_OUT and found.start() == 0 and found[0].count("\n") >= y - start:
            return not any(c in found[0] for c in controls)
    return False


class IdleSessions:
    def __init__(self, directory: SessionDirectory, recovery: RecoveryService, monitor: Monitor, hours: int) -> None:
        self.directory = directory
        self.local = directory.local
        self.recovery = recovery
        self.monitor = monitor
        self.hours = hours
        self.on_woke: Callable[[str], None] | None = None

    def _available(self, record: SessionRecord) -> bool:
        return bool(
            record.agent_id
            and Path(record.cwd).is_dir()
            and (
                self.directory.interrupted_transcript(record.id)
                or self.directory.stored_locator(record.id, record.runtime)
            )
        )

    def _ready(self, record: SessionRecord) -> bool:
        pane = self.local.tmux.pane_info(record.pane)
        runtime = self.local.runtime_of(record)
        if (
            not pane
            or pane.dead
            or pane.attached
            or not launched(record, pane)
            or not runtime
            or not runtime.config.resume
        ):
            return False
        captured = self.local.tmux.capture_box(record.pane)
        return captured is not None and empty_prompt(runtime, *captured)

    def sleep(self, sid: str, now: datetime) -> bool:
        if not self.hours or self.local.is_concierge(sid):
            return False
        cutoff = now - timedelta(hours=self.hours)
        lock = self.directory.input_lock(sid)
        if not lock.acquire(blocking=False):
            return False
        try:
            record = self.local.repo.get(sid)
            if not record or record.source != SessionSource.LAUNCHED or record.interrupted_at or not record.agent_id:
                return False
            if (
                (record.last_active_at and record.last_active_at > cutoff)
                or (record.activity_at or record.created_at) > cutoff
                or self.monitor.viewed(sid)
            ):
                return False
            if not eligible(self.directory.get(sid), cutoff) or not self._available(record):
                return False
            # A message, a changed pane, or a late hook during lookup cancels this pass.
            if self.local.repo.get(sid) != record or not self._ready(record):
                return False
            if not eligible(self.directory.get(sid), cutoff) or self.monitor.viewed(sid):
                return False
            self.local.sleep_pane(record)
            self.monitor.sessions_changed()
            logger.info("put idle session %s to sleep", sid)
            return True
        finally:
            lock.release()

    def wake(self, sid: str) -> None:
        """Called under the session's input lock, for the owner's message or a teammate's. Only the ordinary send
        path delivers it."""
        record = self.local.repo.get(sid)
        if record is None or not record.sleeping:
            return
        runtime = self.local.runtime_of(record)
        if not runtime:
            raise Conflict("The sleeping session's runtime is unavailable")
        if record.agent_id is not None and (not runtime.config.resume or not self._available(record)):
            raise Conflict("The sleeping session's original conversation or folder is unavailable")
        if record.agent_id is None and not os.path.isdir(record.cwd):
            raise Conflict("The sleeping session's working folder is unavailable")
        self.recovery.recover([sid])
        self.monitor.sessions_changed()
        deadline = time.monotonic() + WAKE_SECONDS
        while time.monotonic() < deadline:
            current = self.local.record(sid)
            if current.interrupted_at or (record.agent_id is not None and current.agent_id != record.agent_id):
                break
            if self._ready(current):
                self.local.repo.screen_activity(sid, datetime.now(UTC))
                if self.on_woke is not None:
                    self.on_woke(sid)
                return
            time.sleep(0.15)
        raise Conflict("Session could not resume at an empty prompt. Your message was not sent.")

    async def run(self) -> None:
        if not self.hours:
            return
        # Give the monitor its first capture. Stagger closes so active inputs can always take priority.
        await asyncio.sleep(30)
        while True:
            now = datetime.now(UTC)
            try:
                for record in await asyncio.to_thread(self.local.repo.list):
                    if record.interrupted_at or not record.agent_id:
                        continue
                    try:
                        if await asyncio.to_thread(self.sleep, record.id, now):
                            await asyncio.sleep(0.5)
                    except Exception:
                        logger.exception("could not put idle session %s to sleep", record.id)
            except Exception:
                logger.exception("could not check idle sessions")
            await asyncio.sleep(60)
