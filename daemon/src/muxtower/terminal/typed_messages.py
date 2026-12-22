"""The messages muxtower typed into panes and has no proof of yet: noted as they are typed, kept across a restart, let
go once told (`submit.py` says how it all works, and checks them; `given_up.py` what becomes of one given up on)."""

import logging
import math
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path

from muxtower.attachments.store import as_pasted
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.models import UnsentInput
from muxtower.sessions.monitor import Monitor
from muxtower.sessions.service import SessionService
from muxtower.terminal.ports import PaneRef, TypedStore
from muxtower.terminal.typed import Look, Typed, flat

logger = logging.getLogger("muxtower.submit")


class TypedMessages:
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
