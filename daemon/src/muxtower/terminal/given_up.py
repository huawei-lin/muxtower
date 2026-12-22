"""A message typed whose Enter was never taken (`Session.unsent`): sent before the next one an agent types (`push`), or
as the owner says (`resolve`). `submit.py` says how it all works."""

import logging
from datetime import UTC, datetime
from uuid import uuid4

from muxtower.errors import Conflict, NotFound
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.models import UnsentInput
from muxtower.sessions.pane_threads import note_of
from muxtower.sessions.ports import SessionRecord
from muxtower.terminal.typed import Look, Typed
from muxtower.terminal.typed_messages import TypedMessages

logger = logging.getLogger("muxtower.submit")

GONE = "that message is no longer waiting in the input box"
COVERED = "its input box does not show now (a dialog may cover it): try again once it does"
PUSH_WAITS = (0.25, 0.5, 1.0)  # seconds after each Enter of `push` for the box to show it empty
PUSH_SECONDS = sum(PUSH_WAITS)
PUSH_ROUNDS = 3  # of `push` for one message: past them it waits for the owner, who is told once


class GivenUp(TypedMessages):
    def _give_up(self, session_id: str, typed: Typed) -> None:
        live = self.sessions.live.get(session_id)
        typed.seen = live.screen if live else None
        typed.unsent = UnsentInput(id=uuid4().hex, at=datetime.now(UTC))
        self._keep(session_id, typed)
        self._tell(typed, False)
        self.monitor.sessions_changed()

    # --- before the next message -----------------------------------------------------------------------------

    def push(self, record: SessionRecord, runtime: Runtime) -> bool:
        """Blocking, `PUSH_SECONDS` at most; the caller is about to type into this pane. Its box holds text: when that
        is a message of muxtower's own given up on (`Session.unsent`), its Enter is pressed again, the box read afresh
        before each. Whether it is there no more. One still being checked is left to `check`; anything else is the
        owner's. `PUSH_ROUNDS` for one message: an Enter that only adds a new line is not pressed for ever."""
        config = runtime.config.submit
        with self._lock:
            typed = self._typed.get(record.id)
        if config is None or typed is None or typed.pane != record.pane:
            return False
        if typed.unsent is None:
            if typed.blind is not None and (
                self._look(record.id, typed, runtime, self._box(runtime, record.pane)) is Look.UNKNOWN
            ):  # never recognised there (drawn as other words): no key is safe, and what follows waits on it
                self._tell_stuck(record.id, typed)
            return False
        if typed.pushes >= PUSH_ROUNDS:
            return False
        pressed = False
        for wait in PUSH_WAITS:
            if self._look(record.id, typed, runtime, self._box(runtime, record.pane)) is not Look.HELD:
                break
            if self.monitor.guarded(record):
                return False
            if not pressed:
                pressed, typed.pushes = True, typed.pushes + 1
                self._keep(record.id, typed)
            self.sessions.tmux.send_key(record.pane, config.retry_key)
            self.sleep(wait)
        if self._look(record.id, typed, runtime, self._box(runtime, record.pane)) is not Look.GONE:
            if typed.pushes >= PUSH_ROUNDS:
                self._tell_stuck(record.id, typed)
            return False
        logger.info("session %s: its message given up on left the input box before the next one", record.id)
        self._drop(record.id, typed, verdict=True if pressed else None)  # not pressed: cleared by someone
        return True

    def _tell_stuck(self, session_id: str, typed: Typed) -> None:
        if not typed.stuck:
            typed.stuck = True
            logger.warning("session %s: its message in the input box cannot be sent: left to the owner", session_id)
            self.stuck(session_id)

    # --- the owner's Send ------------------------------------------------------------------------------------

    def resolve(self, session_id: str, unsent_id: str, *, send: bool) -> None:
        """The owner's answer to "typed but not sent": Send presses Enter alone, after reading the box again
        (409 when it no longer holds that message); otherwise it is let be. The caller holds the pane's lock."""
        with self._lock:
            typed = self._typed.get(session_id)
        if typed is None or typed.unsent is None or typed.unsent.id != unsent_id:
            raise NotFound(GONE)
        if not send:
            self._drop(session_id, typed, verdict=None)
            return
        record = self.sessions.record(session_id)
        runtime = self.sessions.runtime_of(record)
        config = runtime.config.submit if runtime else None
        box = self._box(runtime, record.pane) if runtime else None
        if self.monitor.guarded(record):
            self._drop(session_id, typed, verdict=None)
            raise Conflict(note_of(self.sessions.live_of(session_id)))
        look = self._look(session_id, typed, runtime, box) if runtime is not None else Look.GONE
        if look is Look.NO_BOX:
            raise Conflict(COVERED)
        if config is None or look is not Look.HELD:
            self._drop(session_id, typed, verdict=None)
            raise Conflict(GONE)
        self.sessions.tmux.send_key(record.pane, config.retry_key)
        with self._lock:
            typed.unsent, typed.seen, typed.presses, typed.since = None, None, config.retries, self.clock()
        self.monitor.sessions_changed()
