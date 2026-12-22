"""One message muxtower typed into a pane, and whether the input box still holds it (`submit.py`).

The box shows a message as its text, or, pasted and long, as the agent's own token for it (`SubmitConfig.pasted`:
"[Pasted text #12 +39 lines]"). The token hides the text, so it counts as this message only when what it says (its
lines, its characters) is what was pasted, and, once seen, only as that very token: the owner's own paste is
another."""

import hashlib
import threading
from dataclasses import dataclass, field
from enum import StrEnum

from muxtower.runtimes.spec import Runtime
from muxtower.sessions.live import ScreenState
from muxtower.sessions.models import UnsentInput
from muxtower.terminal.ports import PaneRef, StoredTyped


def flat(text: str) -> str:
    """Text without its whitespace: the box wraps lines and indents the continued ones."""
    return "".join(text.split())


def digest_of(flattened: str) -> str:
    return hashlib.sha256(flattened.encode("utf-8", "surrogatepass")).hexdigest()


class Look(StrEnum):
    """What the input box shows of a message typed into it."""

    NO_BOX = "no box"  # none to read: a dialog covers it, or the screen could not be read
    HELD = "held"  # exactly that message
    JOINED = "joined"  # that message and more: someone typed around it
    GONE = "gone"  # empty, or something else


@dataclass
class Typed:
    pane: PaneRef
    expected: str | None  # what the box holds while it is unsent (`flat`), after its pictures; None: read back
    images: int  # pictures pasted ahead of it: each shows as the runtime's `image` token
    since: float  # when its last Enter was pressed (clock); infinite while it is being typed
    digest: str = ""  # of `expected`
    prefix: str = ""  # the files' paths ahead of the words (`flat`): each a paste of its own, never collapsed with them
    lines: int | None = None  # new lines in the words, when they were pasted (None: typed as keys)
    chars: int | None = None  # their characters, likewise
    token: str | None = None  # the token the box showed for them, once seen
    presses: int = 0  # Enters pressed again
    unsent: UnsentInput | None = None
    seen: ScreenState | None = None  # the capture it was found unsent on: a later one may show it went
    seq: int = 0  # its place among the messages typed (`SubmitChecks.mark`)
    went: bool | None = None  # the verdict: sent (or let go), or not; None while not known
    told: threading.Event = field(default_factory=threading.Event)  # set once `went` says

    def __post_init__(self) -> None:
        if self.expected is not None and not self.digest:
            self.digest = digest_of(self.expected)

    def is_prompt(self, prompt: str) -> bool:
        """Whether an agent's prompt, as its hook gives it, is (or holds) this message."""
        said = flat(prompt)
        return self.expected in said if self.expected is not None else digest_of(said) == self.digest

    def look(self, runtime: Runtime, screen: str | None) -> Look:
        """What the box shows of it, its pictures' tokens first. The token it shows collapsed as is kept (`token`)."""
        box = runtime.typed_in(screen) if screen is not None else None
        if box is None:
            return Look.NO_BOX
        for _ in range(self.images):
            box = box.lstrip()
            image = runtime.submit_image.match(box) if runtime.submit_image else None
            if not image:
                return Look.GONE
            box = box[image.end() :]
        shown = flat(box)
        if digest_of(shown) == self.digest:
            return Look.HELD
        if (found := self._collapsed(runtime, " ".join(box.split()))) is not None:
            token, around = found
            if flat(around) == self.prefix:
                self.token = token
                return Look.HELD
            return Look.JOINED
        return Look.JOINED if self.expected and self.expected in shown else Look.GONE

    def _collapsed(self, runtime: Runtime, box: str) -> tuple[str, str] | None:
        """The token in the box that stands for this message, and what is around it."""
        if self.lines is None or runtime.submit_pasted is None:
            return None
        at = 0
        while found := runtime.submit_pasted.search(box[at:]):
            if found.end() == 0:
                return None
            start, end = at + found.start(), at + found.end()
            token = box[start:end]
            said = found.groupdict()
            # Neither said: a paste of one line, for an agent that counts lines.
            counts = "chars" not in said and int(said.get("lines") or 0) == self.lines
            counts = counts or ("chars" in said and int(said["chars"] or 0) == self.chars)
            if counts and self.token in (None, token):
                return token, box[:start] + box[end:]
            at = end
        return None

    def stored(self, session_id: str) -> StoredTyped:
        socket, pane_id = self.pane.socket, self.pane.pane_id
        return StoredTyped(session_id, socket, pane_id, self.digest, self.lines, self.chars, self.images, self.token)

    @classmethod
    def read_back(cls, row: StoredTyped, pane: PaneRef, now: float) -> "Typed":
        return cls(pane, None, row.images, now, row.digest, lines=row.lines, chars=row.chars, token=row.token)
