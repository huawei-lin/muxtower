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

from muxtower.runtimes.models import AgentState
from muxtower.terminal.given_up import GivenUp
from muxtower.terminal.typed import Look, Typed

logger = logging.getLogger("muxtower.submit")

# How long, past its agent's work, a hook may still say that one given up on, now gone from the box, was sent.
LEFT_SECONDS = 5.0


class SubmitChecks(GivenUp):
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
