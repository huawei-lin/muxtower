import time

from muxtower.attachments.store import AttachmentStore, as_pasted
from muxtower.errors import BoxTaken, NotFound
from muxtower.sessions.monitor import Monitor
from muxtower.sessions.ports import SessionRecord
from muxtower.sessions.service import SessionService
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


def _needs_paste(text: str) -> bool:
    """Whether `text` must go as a bracketed paste rather than individual key presses.

    Multi-line, long, non-printable, or non-ASCII text cannot safely be typed key-by-key: newlines act as
    Enter, control bytes trigger terminal shortcuts, and TUI runtimes map macOS Option-key Unicode characters
    (such as U+201C ``“`` for Option+[, U+2018 ``‘`` for Option+], and U+00B5 ``µ`` for Option+m) to Alt
    shortcuts when received as raw keystrokes instead of a bracketed paste."""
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

    def send(self, session_id: str, body: SendInput) -> None:
        record = self.sessions.record(session_id)
        tmux = self.sessions.tmux
        files = self.attachments.paths(session_id, body.attachments)  # each one there, before anything is typed
        if body.text is not None and body.dialog_rule is None:
            self._box_empty(record)
        for image in body.images:  # each becomes [Image #n] in the prompt, ahead of the words
            tmux.paste(record.pane, str(self.images.save(image)))
            time.sleep(PASTE_SECONDS)
        for path in files:  # then each file's path, a space after each (`as_pasted`)
            tmux.paste(record.pane, as_pasted(path))
            time.sleep(PASTE_SECONDS)
        if body.text is not None:
            # Typed, newlines, control bytes, and Option-mapped Unicode characters (e.g. U+201C “ -> Option+[)
            # are taken as keystrokes or shortcuts; pasted, the text arrives whole as literal input.
            pasted = _needs_paste(body.text)
            if pasted:
                tmux.paste(record.pane, body.text)
            elif body.text:
                tmux.send_text(record.pane, body.text)
            if body.enter:
                runtime = self.sessions.runtime_of(record)
                delay = runtime.config.enter_delay if runtime else 0.0
                if pause := max(delay, PASTE_SECONDS if pasted else 0.0):
                    time.sleep(pause)
                tmux.send_key(record.pane, "Enter")
                if body.dialog_rule is None:  # into the input box, not a dialog's field: proof looked for
                    self.submits.expect(session_id, record.pane, runtime, body.text, len(body.images), files)
        elif body.key is not None:
            tmux.send_key(record.pane, body.key)
        self.monitor.wake()  # what was typed shows at once, not at the next tick

    def box_taken(self, session_id: str) -> bool:
        """Blocking. Whether its agent's input box holds text now (as `_box_empty` reads it)."""
        try:
            self._box_empty(self.sessions.record(session_id))
        except BoxTaken:
            return True
        return False

    def _box_empty(self, record: SessionRecord) -> None:
        """A message is typed only into an empty input box, as the runtime reads it (`SubmitConfig`): text already
        there (a draft, a message whose Enter was lost) would be sent with it, as one. Refused then (409): a task
        stays held and is tried again; the owner sees why."""
        runtime = self.sessions.runtime_of(record)
        if runtime is None or runtime.config.submit is None:
            return
        ansi = self.sessions.tmux.capture(record.pane, ansi=True)
        if ansi is not None and runtime.typed_text(ansi):
            raise BoxTaken(BOX_TAKEN)

    def resize(self, session_id: str, body: Resize) -> None:
        """Fit the pane to a viewer. Any session may be resized because release() gives the size back."""
        record = self.sessions.record(session_id)
        self.sessions.tmux.resize(record.pane, body.cols, max(body.rows, MIN_ROWS))

    def release(self, session_id: str) -> None:
        """The viewer left or stopped fitting: hand the size back to attached terminals."""
        record = self.sessions.record(session_id)
        self.sessions.tmux.release_size(record.pane)
