"""One message muxtower typed into a pane, and whether the input box still holds it (`submit.py`).

The box shows a message as its text, or, pasted and long, as the agent's own token for it (`SubmitConfig.pasted`:
"[Pasted text #12 +39 lines]"). The token hides the text, so it counts as this message only when what it says (its
lines, its characters) is what was pasted, and, once seen, only as that very token: the owner's own paste is
another."""

import hashlib
import hmac
import threading
from dataclasses import dataclass, field
from enum import StrEnum
from uuid import uuid4

from muxtower.runtimes.spec import Runtime
from muxtower.sessions.live import ScreenState
from muxtower.sessions.models import UnsentInput
from muxtower.terminal.ports import PaneRef, StoredTyped

# Characters of a one-line paste still shown as its words, never as a token: well under where the runtimes with a
# `[submit].pasted` pattern are documented to collapse one (Claude Code past 800, Codex past 1,000).
SHOWN_WHOLE = 200


def flat(text: str) -> str:
    """Text without its whitespace: the box wraps lines and indents the continued ones."""
    return "".join(text.split())


def digest_of(flattened: str, key: bytes) -> str:
    """Kept across a restart: keyed, as a short message ("yes") would be guessed from a plain hash."""
    return hmac.new(key, flattened.encode("utf-8", "surrogatepass"), hashlib.sha256).hexdigest()


class Look(StrEnum):
    """What the input box shows of a message typed into it. GONE is said only on evidence: the box is empty, or it
    holds something else and this message was recognised there before. A box that holds what cannot be told is
    UNKNOWN: the message stays muxtower's own, as it may be drawn in a way nobody declared."""

    NO_BOX = "no box"  # none to read: a dialog covers it, or the screen could not be read
    HELD = "held"  # exactly that message
    JOINED = "joined"  # that message and more: someone typed around it
    UNKNOWN = "unknown"  # text that is not known to be it, nor known not to be
    GONE = "gone"


@dataclass
class Typed:
    pane: PaneRef
    expected: str | None  # what the box holds while it is unsent (`flat`), after its pictures; None: read back
    images: int  # pictures pasted ahead of it: each shows as the runtime's `image` token
    since: float  # when its last Enter was pressed (clock); infinite while it is being typed
    key: bytes = b""  # of the digest
    digest: str = ""  # of `expected`
    prefix: str = ""  # the files' paths ahead of the words (`flat`): each a paste of its own, never collapsed with them
    lines: int | None = None  # new lines in the words as the agent gets them, when pasted (None: typed as keys)
    chars: int | None = None  # their characters, likewise
    token: str | None = None  # the token the box showed for them, once seen
    known: bool = False  # recognised in the box once: a box without it no longer holds it
    id: str = field(default_factory=lambda: uuid4().hex)  # what its sender knows it by (`SubmitChecks.proved`)
    presses: int = 0  # Enters pressed again
    pushes: int = 0  # rounds of Enter before a later message (`SubmitChecks.push`)
    left: float | None = None  # given up on, then gone from the box unseen: when (a hook may yet prove it sent)
    stuck: bool = False  # the owner was told that it holds back what follows it (`SubmitChecks.stuck`)
    blind: str | None = None  # the screen on which nothing could be told: looked at again once it changes
    unsent: UnsentInput | None = None
    seen: ScreenState | None = None  # the capture it was found unsent on: a later one may show it went
    seq: int = 0  # its place among the messages typed (`SubmitChecks.mark`)
    went: bool | None = None  # the verdict: sent (or let go), or not; None while not known
    told: threading.Event = field(default_factory=threading.Event)  # set once `went` says

    def __post_init__(self) -> None:
        if self.expected is not None and not self.digest:
            self.digest = digest_of(self.expected, self.key)

    def is_prompt(self, prompt: str) -> bool:
        """Whether an agent's prompt, as its hook gives it, is (or holds) this message."""
        said = flat(prompt)
        return self.expected in said if self.expected is not None else digest_of(said, self.key) == self.digest

    def look(self, runtime: Runtime, box: str | None) -> Look:
        """What the box (its text; None: no box shows) says of it. The token it shows collapsed as is kept."""
        if box is None:
            return Look.NO_BOX
        if not box.strip():
            return Look.GONE
        found = self._find(runtime, box)
        self.known = self.known or found is Look.HELD
        return Look.GONE if found is Look.UNKNOWN and self.known else found

    def _find(self, runtime: Runtime, box: str) -> Look:
        """HELD, JOINED or UNKNOWN: its pictures' tokens first, then its words or the token for them."""
        for _ in range(self.images):
            box = box.lstrip()
            image = runtime.submit_image.match(box) if runtime.submit_image else None
            if not image:
                return Look.UNKNOWN
            box = box[image.end() :]
        shown = flat(box)
        if digest_of(shown, self.key) == self.digest:
            return Look.HELD
        if (found := self._collapsed(runtime, " ".join(box.split()))) is not None:
            token, around = found
            if flat(around) == self.prefix:
                self.token = token
                return Look.HELD
            return Look.JOINED
        return Look.JOINED if self.expected and self.expected in shown else Look.UNKNOWN

    def _collapsed(self, runtime: Runtime, box: str) -> tuple[str, str] | None:
        """The token in the box that stands for this message, and what is around it. None for one that was seen there
        as its words: a token there now is another paste, the owner's."""
        if self.lines is None or (self.known and self.token is None) or runtime.submit_pasted is None:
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
            if "chars" not in said and self.lines == 0 and (self.chars or 0) <= SHOWN_WHOLE:
                counts = False  # a short message is pasted too, but shows as its words: that token is the owner's
            counts = counts or ("chars" in said and int(said["chars"] or 0) == self.chars)
            counts = counts or int(said.get("all_lines") or 0) == self.lines + 1
            # Read back and never seen in the box: a token that counts nothing could be any long line, the owner's too.
            told_apart = self.expected is not None or self.token is not None or "chars" in said or self.lines > 0
            if counts and told_apart and self.token in (None, token):
                return token, box[:start] + box[end:]
            at = end
        return None

    def miscounted(self, runtime: Runtime, box: str | None) -> tuple[int, int] | None:
        """Right after its paste: (what the box's token counts, what was pasted) when they differ. Its counting is
        then not as declared (`SubmitConfig.pasted`), and the message is never recognised."""
        if self.lines is None or self.chars is None or self.token or box is None or runtime.submit_pasted is None:
            return None
        found = runtime.submit_pasted.search(" ".join(box.split()))
        if not found:
            return None
        said = found.groupdict()
        if said.get("all_lines") is not None:
            shown, pasted = int(said["all_lines"]), self.lines + 1
        else:
            by_chars = "chars" in said
            shown = int(said.get("chars" if by_chars else "lines") or 0)
            pasted = self.chars if by_chars else self.lines
        return (shown, pasted) if shown != pasted else None

    def stored(self, session_id: str) -> StoredTyped:
        return StoredTyped(
            session_id=session_id,
            socket=self.pane.socket,
            pane_id=self.pane.pane_id,
            digest=self.digest,
            lines=self.lines,
            chars=self.chars,
            images=self.images,
            token=self.token,
            id=self.id,
            pushes=self.pushes,
            known=self.known,
            unsent_at=self.unsent.at if self.unsent else None,
        )

    @classmethod
    def read_back(cls, row: StoredTyped, pane: PaneRef, now: float, key: bytes) -> "Typed":
        """As it was kept: one given up on is still so, no key pressed for it on its own."""
        typed = cls(
            pane, None, row.images, now, key, row.digest, lines=row.lines, chars=row.chars, token=row.token,
            known=row.known, id=row.id, pushes=row.pushes,
        )  # fmt: skip
        if row.unsent_at is not None:
            typed.unsent, typed.went = UnsentInput(id=uuid4().hex, at=row.unsent_at), False
            typed.told.set()
        return typed
