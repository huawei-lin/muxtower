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
next one an agent or muxtower types sends it first (`push`), a few rounds at most. The owner's own never does: they
see the notice and decide. One given up on and then sent after all is told (`proved`).

The send itself returns at once: the checks run after each tick of the capture loop (`check`), a key pressed only
under the pane's input lock, right after reading the screen again. A sender that must know (an agent's
send_message, a team task) waits for the verdict on its own message (`mark` before the send, then `outcome`)."""

import logging
import math
import secrets
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from muxtower.attachments.store import as_pasted
from muxtower.errors import Conflict, NotFound
from muxtower.runtimes.models import AgentState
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
PUSH_SECONDS = sum(PUSH_WAITS)
PUSH_ROUNDS = 3  # of `push` for one message: past them it waits for the owner, who is told once
# How long, past its agent's work, a hook may still say that one given up on, now gone from the box, was sent.
LEFT_SECONDS = 5.0


class SubmitChecks:
    def __init__(self, sessions: SessionService, monitor: Monitor, clock: Callable[[], float] = time.monotonic) -> None:
        self.sessions = sessions
        self.monitor = monitor
        self.clock = clock
        self.sleep: Callable[[float], None] = time.sleep
        self.store: TypedStore | None = None  # set by the app (`read_back`)
        ephemeral = secrets.token_bytes(32)
        self.key: Callable[[], bytes] = lambda: ephemeral  # of what is kept; set by the app: this install's
        # A message whose sender was told it was not sent (or that a daemon before typed) went after all: its id.
        self.proved: Callable[[str], None] = lambda _: None
        # A message no round of `push` could send: its session. The owner is told (set by the app).
        self.stuck: Callable[[str], None] = lambda _: None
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
            self._typed[row.session_id] = Typed.read_back(row, record.pane, self.clock(), self.key())

    def expect(self, session_id: str, pane: PaneRef, runtime: Runtime | None, text: str, images: int,
               files: list[Path], pasted: bool = False) -> bool:  # fmt: skip
        """A message is about to be typed and its Enter pressed: known as muxtower's own from here, its proof looked
        for once `pressed`. False when nothing is checked. Any earlier one is let go."""
        config = runtime.config.submit if runtime else None
        prefix = flat("".join(as_pasted(path) for path in files))
        expected = prefix + flat(text)
        checked = config is not None and expected and (not images or (runtime and runtime.submit_image))
        key = self.key() if checked else b""
        typed: Typed | None = None
        with self._lock:
            before = self._typed.pop(session_id, None)
            self._seq += 1
            if checked:
                typed = Typed(pane, expected, images, math.inf, key, prefix=prefix, seq=self._seq)
                if pasted:  # tmux pastes each new line as a carriage return, and the agent counts each of those
                    typed.lines, typed.chars = text.count("\n") + text.count("\r"), len(text)
                self._typed[session_id] = typed
        self._mine.last = (self._seq, session_id, typed)
        if before is not None:
            self._forget(session_id)
        if typed is not None:
            self._keep(session_id, typed)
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

    def pasted(self, session_id: str, runtime: Runtime) -> None:
        """Blocking. It was just pasted, its Enter not pressed yet: how the box shows it is learnt now, while nothing
        else can be there, and kept, so it is known whatever comes next (its Enter lost, a restart)."""
        with self._lock:
            typed = self._typed.get(session_id)
        if typed is None or typed.token is not None:
            return
        try:
            box = self._box(runtime, typed.pane)
        except Exception:  # noqa: BLE001 - its Enter goes in all the same: `check` reads the box later
            logger.warning("session %s: its input box could not be read after a paste", session_id)
            return
        self._look(session_id, typed, runtime, box)
        if counts := typed.miscounted(runtime, box):
            logger.warning("session %s: its input box counts a paste as %d, muxtower as %d: it cannot be recognised "
                           "there", session_id, *counts)  # fmt: skip

    def failed(self, session_id: str, runtime: Runtime | None) -> bool:
        """Blocking. Typing it raised. True: it is in the box all the same, and is seen to like any (its Enter
        pressed, or said not sent), so its sender must not hear of a failure and type it again. With nothing in the
        box it is let go, unproved. Else (the box cannot be read, or not told) the failure stands, though it may be
        there: its sender may type it twice, chosen over never; it stays muxtower's own, so it holds nothing back."""
        with self._lock:
            typed = self._typed.get(session_id)
        if typed is None or runtime is None:
            return False
        try:
            box = self._box(runtime, typed.pane)
        except Exception:  # noqa: BLE001 - the first failure is raised, not this one
            box = None
        if box is not None and not box.strip():
            self._drop(session_id, typed, verdict=None)
            return False
        self.pressed(session_id)
        return self._look(session_id, typed, runtime, box) in (Look.HELD, Look.JOINED)

    def typed_id(self, session_id: str) -> str | None:
        """The id of the message this thread typed last, there (`proved`)."""
        _, typed_into, typed = getattr(self._mine, "last", (0, None, None))
        return typed.id if typed is not None and typed_into == session_id else None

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
        queued before, the owner's own): then the box is looked at when due. One given up on takes no hook that does
        not say its prompt: that may be any prompt since."""
        with self._lock:
            typed = self._typed.get(session_id)
        if typed is None:
            return
        given_up = typed.unsent is not None or typed.left is not None
        if typed.is_prompt(prompt) if prompt is not None else not given_up:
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
                self._drop(session_id, typed, verdict=None)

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
        if typed.left is not None:
            if self.sessions.effective(record).state == AgentState.BUSY:
                typed.left = self.clock()  # it may wait in its agent's queue: its hook comes as it is taken in
            elif self.clock() - typed.left >= LEFT_SECONDS:
                self._drop(session_id, typed, verdict=None)
            return
        if typed.unsent is not None:
            if screen is not None and screen is not typed.seen:
                look = self._look(session_id, typed, runtime, runtime.typed_in(screen.text))
                if look is Look.JOINED:
                    self._drop(session_id, typed, verdict=None)  # changed in the terminal: no longer ours to say
                elif look is Look.GONE:  # sent from the terminal, or cleared there: only a hook tells which
                    typed.unsent, typed.left = None, self.clock()
                    self.monitor.sessions_changed()
            return
        if self.clock() - typed.since < config.wait_after(typed.presses):
            return
        if typed.blind is not None and (screen is None or screen.text == typed.blind):
            return  # the screen on which nothing could be told: nothing to read afresh
        lock = self.input_lock(session_id) if self.input_lock else None
        if lock is not None and not lock.acquire(blocking=False):
            return  # another send to this pane is under way: look again at the next tick
        try:
            with self._lock:
                if self._typed.get(session_id) is not typed:
                    return  # sent again, proved or let go meanwhile
            look = self._look(session_id, typed, runtime, self._box(runtime, record.pane))
            if self.monitor.guarded(record):
                # Never pressed in a pane that may show another composer; settled unproved, as above.
                if self.clock() - typed.since >= config.give_up_after:
                    self._drop(session_id, typed, verdict=None)
                return
            if look in (Look.NO_BOX, Look.UNKNOWN):
                # A dialog came up, or the box holds text not known to be it: never touched. Its sender is not kept
                # waiting, but the message may be there, so it stays ours and is looked at as the screen changes.
                self._tell(typed, None)
                typed.blind = screen.text if screen is not None else ""
                return
            typed.blind = None
            if look is Look.JOINED:
                logger.warning("session %s: its message is in the input box with other text: left alone", session_id)
                self._drop(session_id, typed, verdict=False)
                return
            if look is Look.GONE:  # sent; whatever the box holds now is not it. Logged without the text.
                logger.debug("session %s: its message left the input box", session_id)
                # One a daemon before typed: gone before an Enter of ours, it may as well have been cleared.
                self._drop(session_id, typed, verdict=None if typed.expected is None and not typed.presses else True)
                return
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
        if verdict is True and (current.went is False or current.expected is None):
            self.proved(current.id)

    def _box(self, runtime: Runtime, pane: PaneRef) -> str | None:
        """Blocking. What is typed in the pane's input box now: "" when it is empty or shows only ghost text."""
        captured = self.sessions.tmux.capture_box(pane)
        return runtime.typed_text(*captured) if captured is not None else None

    def _look(self, session_id: str, typed: Typed, runtime: Runtime, box: str | None) -> Look:
        """Blocking. What the box shows of it (`Typed.look`); what that taught of it is kept at once."""
        before = typed.token, typed.known
        look = typed.look(runtime, box)
        if (typed.token, typed.known) != before:
            self._keep(session_id, typed)
        return look

    def _keep(self, session_id: str, typed: Typed) -> None:
        if self.store is not None and not typed.prefix:  # with files its token needs their paths, which are not kept
            self.store.save(typed.stored(session_id))

    def _forget(self, session_id: str) -> None:
        if self.store is not None:
            self.store.drop(session_id)
