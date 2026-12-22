import logging
import time
from pathlib import Path

from muxtower.attachments.store import AttachmentStore, as_pasted
from muxtower.errors import BoxTaken, InputDisabled, NotFound
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.monitor import Monitor
from muxtower.sessions.ports import SessionRecord
from muxtower.sessions.service import SessionService
from muxtower.terminal.as_sent import as_sent
from muxtower.terminal.images import ImageDrop
from muxtower.terminal.models import Resize, Screen, SendInput
from muxtower.terminal.submit import SubmitChecks

MAX_HISTORY = 5000
# A phone's terminal view can be only a few rows tall. Width decides how text wraps and follows the
# client; height never drops below this, so an agent always has room to draw its dialogs.
MIN_ROWS = 40


PASTE_SECONDS = 0.3  # for the agent to take a paste in before what follows
TYPE_UP_TO = 200  # characters of a single printable ASCII line typed as keys; other text is pasted
BOX_TAKEN = "the agent's input box already holds text: send or clear it there first"
logger = logging.getLogger("muxtower.terminal")


def _is_pasted(text: str) -> bool:
    """Whether `text` (`as_sent`) goes as one bracketed paste, not as key presses: the one place that decides it.
    Typed, a new line is an Enter (Claude Code kept only the last lines of a long message), a tab completes, and a
    character macOS types with Option (“ is Option+[, ‘ Option+], µ Option+m) is taken by some agents for that
    Alt shortcut, and the letters after it for keys of the panel it opened."""
    return len(text) > TYPE_UP_TO or not (text.isascii() and text.isprintable())


class TerminalService:
    def __init__(
        self, sessions: SessionService, monitor: Monitor, images: ImageDrop, attachments: AttachmentStore
    ) -> None:
        self.sessions = sessions
        self.monitor = monitor
        self.images = images
        self.attachments = attachments
        self.submits = SubmitChecks(sessions, monitor)  # whether what was typed was sent (`submit.py`)

    def screen(self, session_id: str, history: int) -> Screen:
        record = self.sessions.record(session_id)
        history = max(0, min(history, MAX_HISTORY))
        text = self.sessions.tmux.capture(record.pane)
        if text is None:
            raise NotFound("pane is gone")
        ansi = self.sessions.tmux.capture(record.pane, ansi=True, history=history)
        return Screen(session_id=session_id, text=text, ansi=ansi)

    def send(self, session_id: str, body: SendInput, push: bool = False) -> None:
        """`push`: a message muxtower typed there before and gave up on is sent first (`SubmitChecks.push`): for what
        agents and muxtower type. Never for the owner's own, who sees it waiting and decides."""
        record = self.sessions.record(session_id)
        checked = pasted = False
        text = ""
        files = self.attachments.paths(session_id, body.attachments)  # each one there, before anything is typed
        if body.text is not None and body.dialog_rule is None:
            if push and not body.text.startswith("/"):
                self._takes_messages(record)
            self._box_empty(record, push)
        if body.text is not None:
            text = as_sent(self._words(record, body, bool(files)))
            pasted = _is_pasted(text)
            if body.enter and body.dialog_rule is None:
                # Known as muxtower's own before a key of it goes in, whatever fails on the way.
                checked = self.submits.expect(
                    session_id, record.pane, self.sessions.runtime_of(record), text, len(body.images), files, pasted
                )
        try:
            self._type(record, body, files, text, pasted, checked)
        except Exception:
            if not checked or not self.submits.failed(session_id, self.sessions.runtime_of(record)):
                raise
            # In the box though tmux failed: raising would have it typed again, once this one went.
            logger.warning("session %s: typing failed, yet its message is in the input box", session_id)
        if checked:
            self.submits.pressed(session_id)
        self.monitor.wake()  # what was typed shows at once, not at the next tick

    def _type(self, record: SessionRecord, body: SendInput, files: list[Path], text: str, pasted: bool,
              checked: bool) -> None:  # fmt: skip
        """The keys and pastes of one send. `text`: its words, `pasted` or typed. `checked`: it is looked after
        (`SubmitChecks`)."""
        tmux = self.sessions.tmux
        for image in body.images:  # each becomes [Image #n] in the prompt, ahead of the words
            tmux.paste(record.pane, str(self.images.save(image)))
            time.sleep(PASTE_SECONDS)
        for path in files:  # then each file's path, a space after each (`as_pasted`)
            tmux.paste(record.pane, as_pasted(path))
            time.sleep(PASTE_SECONDS)
        if body.text is not None:
            runtime = self.sessions.runtime_of(record)
            if pasted:
                tmux.paste(record.pane, text)
            elif text:
                tmux.send_text(record.pane, text)
            if body.enter:
                delay = runtime.config.enter_delay if runtime else 0.0
                if pause := max(delay, PASTE_SECONDS if pasted else 0.0):
                    time.sleep(pause)
                if pasted and checked and runtime is not None:
                    self.submits.pasted(record.id, runtime)
                try:
                    tmux.send_key(record.pane, "Enter")
                except Exception:
                    if not checked:
                        raise
                    # The words are in the box: failing here would have them typed again after themselves. The
                    # check presses it again, or says they were not sent.
                    logger.warning("session %s: Enter failed, looked at again", record.id)
        elif body.key is not None:
            tmux.send_key(record.pane, body.key)

    def _words(self, record: SessionRecord, body: SendInput, files: bool) -> str:
        """What is typed for `body.text`: a picture sent alone gets the runtime's words for it."""
        text = body.text or ""
        if not (body.enter and body.dialog_rule is None and body.images) or files or text.strip():
            return text
        runtime = self.sessions.runtime_of(record)
        return (runtime.config.image_only_text if runtime else None) or text

    def box_taken(self, session_id: str) -> bool:
        """Blocking. Whether its agent's input box holds text now (as `_box_empty` reads it)."""
        try:
            self._box_empty(self.sessions.record(session_id))
        except BoxTaken:
            return True
        return False

    def _takes_messages(self, record: SessionRecord) -> None:
        """What agents and muxtower type would be lost in a box that takes none (`SubmitConfig.disabled`): refused
        (409), and a task stays held. Not a command, which such a box can still take, nor the owner's own words: the
        agent answers those itself, before their eyes."""
        runtime = self.sessions.runtime_of(record)
        if runtime is None or not runtime.submit_disabled:
            return
        captured = self.sessions.tmux.capture_box(record.pane)
        if captured is not None and runtime.input_disabled(captured[0]):
            raise InputDisabled

    def _box_empty(self, record: SessionRecord, push: bool = False) -> None:
        """A message is typed only into an empty input box, as the runtime reads it (`SubmitConfig`): text already
        there (a draft, a message whose Enter was lost) would be sent with it, as one. Refused then (409): a task
        stays held and is tried again; the owner sees why. `push`: a message of muxtower's own still there, given up
        on, is sent first (`SubmitChecks.push`), so it never holds back what follows it."""
        runtime = self.sessions.runtime_of(record)
        if runtime is None or runtime.config.submit is None:
            return
        if self._holds_text(record, runtime) and not (
            push and self.submits.push(record, runtime) and not self._holds_text(record, runtime)
        ):
            raise BoxTaken(BOX_TAKEN)

    def _holds_text(self, record: SessionRecord, runtime: Runtime) -> bool:
        captured = self.sessions.tmux.capture_box(record.pane)
        return captured is not None and bool(runtime.typed_text(*captured))

    def resize(self, session_id: str, body: Resize) -> None:
        """Fit the pane to a viewer. Any session may be resized because release() gives the size back."""
        record = self.sessions.record(session_id)
        self.sessions.tmux.resize(record.pane, body.cols, max(body.rows, MIN_ROWS))

    def release(self, session_id: str) -> None:
        """The viewer left or stopped fitting: hand the size back to attached terminals."""
        record = self.sessions.record(session_id)
        self.sessions.tmux.release_size(record.pane)
