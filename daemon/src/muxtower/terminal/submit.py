"""Whether a message typed into a pane was sent: told by evidence, never assumed from a delay.

Characters that reach an agent in one read with the Enter right behind them can be taken for a paste, and the
Enter for a new line in it (Claude Code past about 64 characters): the message then sits in its input box. That
happens when the agent reads late (a busy moment), however long the pause before the Enter. So after a message
is typed and its Enter pressed, the runtime's `[submit]` says how to tell it went (`SubmitConfig`): one of its
hook events (UserPromptSubmit), or its input box no longer holding the message. Without either after
`retry_after`, while the box holds exactly what was typed (whitespace aside: the box wraps), its Enter is pressed
once more; still there `give_up_after` later, the session says so (`Session.unsent`) until the box changes, and
the owner's Send presses Enter alone. The box holding anything else is never touched.

The send itself returns at once: the checks run after each tick of the capture loop (`check`), a key pressed only
under the pane's input lock, right after reading the screen again. A sender that must know (an agent's
send_message, a team task) waits for the verdict on its own message (`mark` before the send, then `outcome`)."""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from muxtower.attachments.store import as_pasted
from muxtower.errors import Conflict, NotFound
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.live import ScreenState
from muxtower.sessions.models import UnsentInput
from muxtower.sessions.monitor import Monitor
from muxtower.sessions.pane_threads import note_of
from muxtower.sessions.service import SessionService
from muxtower.terminal.ports import PaneRef

logger = logging.getLogger("muxtower.submit")

GONE = "that message is no longer waiting in the input box"


def flat(text: str) -> str:
    """Text without its whitespace: the box wraps lines and indents the continued ones."""
    return "".join(text.split())


@dataclass
class Typed:
    pane: PaneRef
    expected: str  # what the box holds while it is unsent (`flat`), after its pictures
    images: int  # pictures pasted ahead of it: each shows as the runtime's `image` token
    since: float  # when its last Enter was pressed (clock)
    retried: bool = False
    unsent: UnsentInput | None = None
    seen: ScreenState | None = None  # the capture it was found unsent on: a later one may show it went
    seq: int = 0  # its place among the messages typed (`mark`)
    went: bool | None = None  # the verdict: sent (or let go), or not; None while not known
    told: threading.Event = field(default_factory=threading.Event)  # set once `went` says


class SubmitChecks:
    def __init__(self, sessions: SessionService, monitor: Monitor, clock: Callable[[], float] = time.monotonic) -> None:
        self.sessions = sessions
        self.monitor = monitor
        self.clock = clock
        # Set by the app: the pane's input lock (`SessionDirectory`), so no key goes in amid another send.
        self.input_lock: Callable[[str], threading.Lock] | None = None
        self._typed: dict[str, Typed] = {}
        self._lock = threading.Lock()
        self._seq = 0
        # The message each thread typed last, as (seq, session, its Typed or None when nothing is checked): a send
        # runs in its sender's thread, so `outcome` waits on that sender's own message, never on a later one typed
        # into the same pane by another sender meanwhile.
        self._mine = threading.local()
        # Whether a verdict can come: only while the capture loop ticks (a test drives the ticks itself).
        self.verdicts: Callable[[], bool] = lambda: self.monitor.looping

    # --- from a send -----------------------------------------------------------------------------------------

    def expect(self, session_id: str, pane: PaneRef, runtime: Runtime | None, text: str, images: int,
               files: list[Path]) -> None:  # fmt: skip
        """A message was just typed and its Enter pressed: look for proof that it went. Any earlier one is let go."""
        config = runtime.config.submit if runtime else None
        expected = flat("".join(as_pasted(path) for path in files) + text)
        checked = config is not None and expected and (not images or (runtime and runtime.submit_image))
        with self._lock:
            before = self._typed.pop(session_id, None)
            self._seq += 1
            typed = Typed(pane, expected, images, self.clock(), seq=self._seq) if checked else None
            if typed is not None:
                self._typed[session_id] = typed
        self._mine.last = (self._seq, session_id, typed)
        if before is not None:
            self._tell(before, None if before.unsent is None else before.went)  # let go: no longer known
            if before.unsent is not None:
                self.monitor.sessions_changed()

    def mark(self) -> int:
        """Where the messages typed are now: `outcome` after it looks only at one typed since."""
        with self._lock:
            return self._seq

    def outcome(self, session_id: str, after: int, timeout: float) -> bool | None:
        """Blocking, up to `timeout`. Whether the message this thread typed into it since `after` went: True
        (proved, or nothing to check: none typed since, or its runtime says no way to tell), False (typed but not
        sent: `Session.unsent`), None (not known in time, or let go: another message typed after it there)."""
        last: tuple[int, str | None, Typed | None] = getattr(self._mine, "last", (0, None, None))
        seq, typed_into, typed = last
        if seq <= after or typed_into != session_id or typed is None:
            return True
        if not self.verdicts() or not typed.told.wait(timeout):
            return None
        return typed.went

    @staticmethod
    def _tell(typed: Typed, went: bool | None) -> None:
        if not typed.told.is_set():
            typed.went = went
            typed.told.set()

    def submitted(self, session_id: str) -> None:
        """Its agent said a prompt went in (a `hook_events` hook): proof enough."""
        self._drop(session_id)

    # --- after each capture ----------------------------------------------------------------------------------

    def check(self) -> None:
        """Blocking (reads the screen, may press a key): from the capture loop's thread, after each tick."""
        with self._lock:
            waiting = list(self._typed.items())
        for session_id, typed in waiting:
            try:
                self._check(session_id, typed)
            except Exception:
                logger.exception("session %s: checking that its message was sent failed", session_id)
                self._drop(session_id, typed)

    def _check(self, session_id: str, typed: Typed) -> None:
        record = self.sessions.repo.get(session_id)
        runtime = self.sessions.runtime_of(record) if record else None
        config = runtime.config.submit if runtime else None
        if record is None or runtime is None or config is None or record.pane != typed.pane:
            self._drop(session_id, typed)
            return
        live = self.sessions.live.get(session_id)
        if live and live.shared:
            # Only a main-thread submit hook proves delivery. The visible box may
            # belong to a side chat. Never retry Enter there.
            if self.clock() - typed.since >= config.give_up_after:
                self._drop(session_id, typed, verdict=None)
            return
        if typed.unsent is not None:
            screen = live.screen if live else None
            if screen is not None and screen is not typed.seen and self._holds(runtime, screen.text, typed) is not True:
                self._drop(session_id, typed)  # sent from the terminal, or changed there: no longer ours to say
            return
        if self.clock() - typed.since < (config.give_up_after if typed.retried else config.retry_after):
            return
        lock = self.input_lock(session_id) if self.input_lock else None
        if lock is not None and not lock.acquire(blocking=False):
            return  # another send to this pane is under way: look again at the next tick
        try:
            with self._lock:
                if self._typed.get(session_id) is not typed:
                    return  # sent again, proved or let go meanwhile
            screen_text = self.sessions.tmux.capture(record.pane)
            holds = self._holds(runtime, screen_text, typed) if screen_text is not None else None
            if self.monitor.guarded(record):
                # Never pressed in a pane that may show another composer; settled unproved, as above.
                if self.clock() - typed.since >= config.give_up_after:
                    self._drop(session_id, typed, verdict=None)
                return
            if holds is not True:
                # Gone from the box (sent), something else in it, or no box to read (a dialog came up): never
                # touched. Logged without the text.
                logger.debug("session %s: its message left the input box (%s)", session_id, holds)
                self._drop(session_id, typed)
                return
            if not typed.retried:
                logger.warning("session %s: its message is still in the input box: %s once more", session_id,
                               config.retry_key)  # fmt: skip
                self.sessions.tmux.send_key(record.pane, config.retry_key)
                typed.retried, typed.since = True, self.clock()
                self.monitor.wake()
                return
        finally:
            if lock is not None:
                lock.release()
        logger.warning("session %s: its message stayed in the input box: typed but not sent", session_id)
        live = self.sessions.live.get(session_id)
        typed.seen = live.screen if live else None
        typed.unsent = UnsentInput(id=uuid4().hex, at=datetime.now(UTC))
        self._tell(typed, False)
        self.monitor.sessions_changed()

    # --- the owner's Send ------------------------------------------------------------------------------------

    def resolve(self, session_id: str, unsent_id: str, *, send: bool) -> None:
        """The owner's answer to "typed but not sent": Send presses Enter alone, after reading the box again
        (409 when it no longer holds that message); otherwise it is let be. The caller holds the pane's lock."""
        with self._lock:
            typed = self._typed.get(session_id)
        if typed is None or typed.unsent is None or typed.unsent.id != unsent_id:
            raise NotFound(GONE)
        if not send:
            self._drop(session_id, typed)
            return
        record = self.sessions.record(session_id)
        runtime = self.sessions.runtime_of(record)
        config = runtime.config.submit if runtime else None
        screen = self.sessions.tmux.capture(record.pane)
        if self.monitor.guarded(record):
            self._drop(session_id, typed, verdict=None)
            raise Conflict(note_of(self.sessions.live_of(session_id)))
        if runtime is None or config is None or screen is None or self._holds(runtime, screen, typed) is not True:
            self._drop(session_id, typed)
            raise Conflict(GONE)
        self.sessions.tmux.send_key(record.pane, config.retry_key)
        with self._lock:
            typed.unsent, typed.seen, typed.retried, typed.since = None, None, True, self.clock()
        self.monitor.sessions_changed()

    def unsent(self, session_id: str) -> UnsentInput | None:
        with self._lock:
            typed = self._typed.get(session_id)
            return typed.unsent if typed else None

    # --- helpers ---------------------------------------------------------------------------------------------

    def _drop(self, session_id: str, typed: Typed | None = None, *, verdict: bool | None = True) -> None:
        with self._lock:
            current = self._typed.get(session_id)
            if current is None or (typed is not None and current is not typed):
                return
            del self._typed[session_id]
        self._tell(current, verdict)  # proved, gone from the box, or let go (an unsent one was told already)
        if current.unsent is not None:
            self.monitor.sessions_changed()

    @staticmethod
    def _holds(runtime: Runtime, screen: str, typed: Typed) -> bool | None:
        """Whether the input box holds exactly that message (its pictures' tokens first); None: no box shows."""
        box = runtime.typed_in(screen)
        if box is None:
            return None
        for _ in range(typed.images):
            box = box.lstrip()
            token = runtime.submit_image.match(box) if runtime.submit_image else None
            if not token:
                return False
            box = box[token.end() :]
        return flat(box) == typed.expected
