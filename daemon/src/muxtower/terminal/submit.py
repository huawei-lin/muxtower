"""Whether a message typed into a pane was sent: told by evidence, never assumed from a delay.

Characters that reach an agent in one read with the Enter right behind them can be taken for a paste, and the
Enter for a new line in it (Claude Code past about 64 characters): the message then sits in its input box. That
happens when the agent reads late (a busy moment), however long the pause before the Enter. So after a message
is typed and its Enter pressed, the runtime's `[submit]` says how to tell it went (`SubmitConfig`): one of its
hook events (UserPromptSubmit, for that prompt), or its input box no longer holding the message. Without either
after `retry_after`, while the box holds exactly what was typed (`typed.py`: as its text, or collapsed as the
agent shows a long paste), its Enter is pressed again, up to `retries` times, each waited for longer; still there,
the session says so (`Session.unsent`) until the box changes, and the owner's Send presses Enter alone. The box
holding anything else is never touched.

A message not proved sent stays known as muxtower's own: across a restart (`TypedStore`), and while a dialog covers
the box. So one left there never passes for the owner's draft, which would hold back every message after it: the
next one sends it first (`push`).

The send itself returns at once: the checks run after each tick of the capture loop (`check`), a key pressed only
under the pane's input lock, right after reading the screen again. A sender that must know (an agent's
send_message, a team task) waits for the verdict on its own message (`mark` before the send, then `outcome`)."""

import logging
import math
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from muxtower.attachments.store import as_pasted
from muxtower.errors import Conflict, NotFound
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.models import UnsentInput
from muxtower.sessions.monitor import Monitor
from muxtower.sessions.pane_threads import note_of
from muxtower.sessions.ports import SessionRecord
from muxtower.sessions.service import SessionService
from muxtower.terminal.ports import PaneRef, TypedStore
from muxtower.terminal.typed import Look, Typed, flat

logger = logging.getLogger("muxtower.submit")

GONE = "that message is no longer waiting in the input box"
COVERED = "its input box does not show now (a dialog may cover it): try again once it does"
PUSH_WAITS = (0.25, 0.5, 1.0)  # seconds after each Enter of `push` for the box to show it empty


class SubmitChecks:
    def __init__(self, sessions: SessionService, monitor: Monitor, clock: Callable[[], float] = time.monotonic) -> None:
        self.sessions = sessions
        self.monitor = monitor
        self.clock = clock
        self.sleep: Callable[[float], None] = time.sleep
        self.store: TypedStore | None = None  # set by the app (`read_back`)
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

    def read_back(self, store: TypedStore) -> None:
        """At startup: what the daemon before typed and had no proof of is looked at again, as if just typed."""
        self.store = store
        for row in store.load():
            record = self.sessions.repo.get(row.session_id)
            if record is None or (record.pane.socket, record.pane.pane_id) != (row.socket, row.pane_id):
                store.drop(row.session_id)
                continue
            self._typed[row.session_id] = Typed.read_back(row, record.pane, self.clock())

    def expect(self, session_id: str, pane: PaneRef, runtime: Runtime | None, text: str, images: int,
               files: list[Path], pasted: bool = False) -> bool:  # fmt: skip
        """A message is about to be typed and its Enter pressed: known as muxtower's own from here, its proof looked
        for once `pressed`. False when nothing is checked. Any earlier one is let go."""
        config = runtime.config.submit if runtime else None
        prefix = flat("".join(as_pasted(path) for path in files))
        expected = prefix + flat(text)
        checked = config is not None and expected and (not images or (runtime and runtime.submit_image))
        with self._lock:
            before = self._typed.pop(session_id, None)
            self._seq += 1
            typed = Typed(pane, expected, images, math.inf, prefix=prefix, seq=self._seq) if checked else None
            if typed is not None:
                if pasted:
                    typed.lines, typed.chars = text.count("\n"), len(text)
                self._typed[session_id] = typed
        self._mine.last = (self._seq, session_id, typed)
        if typed is not None and not prefix:  # with files its token needs their paths, which are not kept
            self._keep(session_id, typed)
        elif before is not None:
            self._forget(session_id)
        if before is not None:
            self._tell(before, None if before.unsent is None else before.went)  # let go: no longer known
            if before.unsent is not None:
                self.monitor.sessions_changed()
        return typed is not None

    def pressed(self, session_id: str) -> None:
        """The message `expect`ed is typed and its Enter pressed (or that failed): its proof is due from now."""
        with self._lock:
            typed = self._typed.get(session_id)
            if typed is not None and typed.since == math.inf:
                typed.since = self.clock()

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

    def submitted(self, session_id: str, prompt: str | None = None) -> None:
        """Its agent said a prompt went in (a `hook_events` hook): proof enough, unless it says another prompt (one
        queued before, the owner's own): then the box is looked at when due."""
        with self._lock:
            typed = self._typed.get(session_id)
        if typed is not None and (prompt is None or typed.is_prompt(prompt)):
            self._drop(session_id, typed)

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
            self._drop(session_id, typed, verdict=None)
            return
        live = self.sessions.live.get(session_id)
        if live and live.shared:
            # Only a main-thread submit hook proves delivery. The visible box may
            # belong to a side chat. Never retry Enter there.
            if self.clock() - typed.since >= config.give_up_after:
                self._drop(session_id, typed, verdict=None)
            return
        screen = live.screen if live else None
        if typed.unsent is not None:
            if screen is not None and screen is not typed.seen:
                if typed.look(runtime, screen.text) in (Look.GONE, Look.JOINED):
                    self._drop(session_id, typed)  # sent from the terminal, or changed there: no longer ours to say
            return
        if self.clock() - typed.since < config.wait_after(typed.presses):
            return
        if typed.told.is_set() and (screen is None or typed.look(runtime, screen.text) is Look.NO_BOX):
            return  # a dialog still covers the box (as the last tick saw it): nothing to read afresh
        lock = self.input_lock(session_id) if self.input_lock else None
        if lock is not None and not lock.acquire(blocking=False):
            return  # another send to this pane is under way: look again at the next tick
        try:
            with self._lock:
                if self._typed.get(session_id) is not typed:
                    return  # sent again, proved or let go meanwhile
            token = typed.token
            look = typed.look(runtime, self.sessions.tmux.capture(record.pane))
            if self.monitor.guarded(record):
                # Never pressed in a pane that may show another composer; settled unproved, as above.
                if self.clock() - typed.since >= config.give_up_after:
                    self._drop(session_id, typed, verdict=None)
                return
            if look is Look.NO_BOX:
                # A dialog came up: never touched. Its sender is not kept waiting, but the message may be under it,
                # so it is looked at once the box shows again.
                self._tell(typed, None)
                return
            if look is Look.JOINED:
                logger.warning("session %s: its message is in the input box with other text: left alone", session_id)
                self._drop(session_id, typed, verdict=False)
                return
            if look is Look.GONE:  # sent; whatever the box holds now is not it. Logged without the text.
                logger.debug("session %s: its message left the input box", session_id)
                self._drop(session_id, typed)
                return
            if typed.token != token and not typed.prefix:
                self._keep(session_id, typed)
            if typed.presses < config.retries:
                logger.warning("session %s: its message is still in the input box: %s once more", session_id,
                               config.retry_key)  # fmt: skip
                self.sessions.tmux.send_key(record.pane, config.retry_key)
                typed.presses, typed.since = typed.presses + 1, self.clock()
                self.monitor.wake()
                return
        finally:
            if lock is not None:
                lock.release()
        logger.warning("session %s: its message stayed in the input box: typed but not sent", session_id)
        self._give_up(session_id, typed)

    def _give_up(self, session_id: str, typed: Typed) -> None:
        live = self.sessions.live.get(session_id)
        typed.seen = live.screen if live else None
        typed.unsent = UnsentInput(id=uuid4().hex, at=datetime.now(UTC))
        self._tell(typed, False)
        self.monitor.sessions_changed()

    # --- before the next message -----------------------------------------------------------------------------

    def push(self, record: SessionRecord, runtime: Runtime) -> bool:
        """Blocking, about 2 s at most; the caller is about to type into this pane. Its box holds text: when that is
        a message of muxtower's own given up on (`Session.unsent`), its Enter is pressed again, the box read afresh
        before each. Whether it went. One still being checked is left to `check`; anything else is the owner's."""
        config = runtime.config.submit
        with self._lock:
            typed = self._typed.get(record.id)
        if config is None or typed is None or typed.unsent is None or typed.pane != record.pane:
            return False
        for wait in PUSH_WAITS:
            if typed.look(runtime, self.sessions.tmux.capture(record.pane)) is not Look.HELD:
                break
            if self.monitor.guarded(record):
                return False
            self.sessions.tmux.send_key(record.pane, config.retry_key)
            self.sleep(wait)
        look = typed.look(runtime, self.sessions.tmux.capture(record.pane))
        if look is not Look.GONE:
            return False
        logger.info("session %s: its message given up on left the input box before the next one", record.id)
        self._drop(record.id, typed)
        return True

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
        look = typed.look(runtime, screen) if runtime is not None else Look.GONE
        if look is Look.NO_BOX:
            raise Conflict(COVERED)
        if config is None or look is not Look.HELD:
            self._drop(session_id, typed)
            raise Conflict(GONE)
        self.sessions.tmux.send_key(record.pane, config.retry_key)
        with self._lock:
            typed.unsent, typed.seen, typed.presses, typed.since = None, None, config.retries, self.clock()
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
        self._forget(session_id)
        self._tell(current, verdict)  # proved, gone from the box, or let go (an unsent one was told already)
        if current.unsent is not None:
            self.monitor.sessions_changed()

    def _keep(self, session_id: str, typed: Typed) -> None:
        if self.store is not None:
            self.store.save(typed.stored(session_id))

    def _forget(self, session_id: str) -> None:
        if self.store is not None:
            self.store.drop(session_id)
