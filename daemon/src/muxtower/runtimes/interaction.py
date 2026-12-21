"""A live interaction area at the bottom of an agent's screen (`[interaction]` of a runtime file): a footer of key
hints ("↑/↓ to navigate · enter to select · esc to cancel"), or a cursor on a list of choices, that says the agent
waits on the owner even where no rule knows the dialog by name and its choices cannot all be read.

One footer predicate serves everything that asks "is this a footer?": the generic detection (`Runtime.classify`),
the input box that must not be found inside a dialog (`Runtime._box_span`, the `[submit]` box), and so the merge
with hooks that waits for the box to come back (`sessions/live.py`). A line is a footer when it holds key hints
only, each a hint pattern of its own, joined by "·", none of them `not_footer` and the line no `chrome`: the status
bar under an agent's input box ("⏵⏵ auto mode on (shift+tab to cycle)", "esc to interrupt") is never one, or the
box would never be found and every send would fail.

Only the bottom counts: a footer, then nothing below it but blank and `chrome` lines, within `bottom_lines`. A
reply quoting a footer sits above the input box (never read as a dialog: `Runtime.dialog_lines`), or above other
output; the agent's transcript view ends with its own status line, which is no chrome."""

import logging
from typing import Annotated

from pydantic import BaseModel, Field

from muxtower.matching import TIMED_OUT
from muxtower.runtimes.kinds import MERGE_SET
from muxtower.runtimes.patterns import ScreenPattern

logger = logging.getLogger("muxtower.runtimes")

HINT_SEPARATOR = "·"
MAX_FOOTER_CHARS = 400  # a longer line is prose, not a footer: nothing is matched on it


class InteractionConfig(BaseModel):
    """What a live interaction area looks like. Empty `hints`: the runtime declares none, and nothing here applies."""

    # One key hint each, matched against the whole hint (a part of a footer line between "·"s, trimmed):
    # "enter to select", "↑/↓ to navigate", "ctrl+g to edit in nano".
    hints: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # Hints that are never a footer's, searched in each part: the status bar's ("esc to interrupt", "shift+tab
    # to cycle"), so a line of them alone is no footer.
    not_footer: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # Lines that may sit under a footer and leave it live, searched in the trimmed line: the status bar, a scroll
    # hint, a count of background tasks. Never a footer themselves.
    chrome: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # How far up from the screen's last line a footer, or the end of a list of choices under its cursor, may sit,
    # with only blank lines, `chrome` and (for the list) a footer below it.
    bottom_lines: int = Field(default=6, ge=1, le=40)


def _compiled(runtime: str, field: str, patterns: list[str]) -> list[ScreenPattern]:
    """Each pattern on its own: one that does not compile is dropped, logged, and the others kept."""
    out: list[ScreenPattern] = []
    for i, pattern in enumerate(patterns):
        try:
            out.append(ScreenPattern(f"{runtime}: interaction.{field}[{i}]", pattern))
        except ValueError as exc:
            logger.error("runtime %s: ignoring interaction.%s[%d]: %s", runtime, field, i, exc)
    return out


def _any(patterns: list[ScreenPattern], text: str, whole: bool = False) -> bool:
    for pattern in patterns:
        found = pattern.match(text) if whole else pattern.search(text)
        if found is not None and found is not TIMED_OUT and (not whole or found.end() == len(text)):
            return True
    return False


class Interaction:
    """A runtime's `[interaction]`, compiled."""

    def __init__(self, runtime: str, config: InteractionConfig) -> None:
        self.config = config
        self.hints = _compiled(runtime, "hints", config.hints)
        self.not_footer = _compiled(runtime, "not_footer", config.not_footer)
        self.chrome = _compiled(runtime, "chrome", config.chrome)

    @property
    def declared(self) -> bool:
        return bool(self.hints)

    def is_chrome(self, line: str) -> bool:
        text = line.strip()
        return bool(text) and len(text) <= MAX_FOOTER_CHARS and _any(self.chrome, text)

    def is_footer(self, line: str) -> bool:
        """Key hints only, joined by "·": each part a whole hint, none `not_footer`, the line no chrome."""
        text = line.strip()
        if not self.hints or not text or len(text) > MAX_FOOTER_CHARS or self.is_chrome(text):
            return False
        parts = [part.strip() for part in text.split(HINT_SEPARATOR)]
        if any(not part for part in parts):
            return False
        return all(_any(self.hints, part, whole=True) and not _any(self.not_footer, part) for part in parts)

    def footer_ends(self, lines: list[str], at: int) -> int | None:
        """The last line of a footer starting at `at`: that line alone, or it and the next joined (a footer the
        screen wrapped), the two as a whole passing the predicate; None when no footer starts there."""
        if self.is_footer(lines[at]):
            return at
        if (
            at + 1 < len(lines)
            and lines[at].strip()
            and self.is_footer(lines[at].strip() + " " + lines[at + 1].strip())
        ):
            return at + 1
        return None

    def quiet_below(self, lines: list[str], after: int) -> bool:
        """Only blank lines and chrome below line `after`, and it within `bottom_lines` of the end."""
        below = lines[after + 1 :]
        if len([line for line in below if line.strip()]) > self.config.bottom_lines:
            return False
        return all(not line.strip() or self.is_chrome(line) for line in below)

    def footer_line(self, lines: list[str]) -> int | None:
        """The first line of the live footer at the bottom of `lines`, or None."""
        if not self.hints:
            return None
        start = max(0, len(lines) - self.config.bottom_lines - 2)
        for at in range(len(lines) - 1, start - 1, -1):
            if not lines[at].strip() or self.is_chrome(lines[at]):
                continue
            if self.is_footer(lines[at]):
                return at if self.quiet_below(lines, at) else None
            # The second line of a wrapped footer: its first line starts one above.
            if at > 0 and lines[at - 1].strip() and self.is_footer(lines[at - 1].strip() + " " + lines[at].strip()):
                return at - 1 if self.quiet_below(lines, at) else None
            return None  # the lowest line that is neither blank nor chrome is no footer
        return None

    def held_footer(self, lines: list[str]) -> str | None:
        """The first footer among `lines` (alone, or wrapped over two, joined), or None: what follows an input box
        never holds one."""
        if not self.hints:
            return None
        for i in range(len(lines)):
            end = self.footer_ends(lines, i)
            if end is not None:
                return " ".join(line.strip() for line in lines[i : end + 1])
        return None

    def holds_footer(self, lines: list[str]) -> bool:
        return self.held_footer(lines) is not None

    @staticmethod
    def keys_of(footer: str) -> list[str]:
        """A footer's keys alone ("esc", "ctrl+x"): each hint's words before its " to ", lower-cased, capped."""
        keys = [part.strip().split(" to ", 1)[0].strip().lower()[:20] for part in footer.split(HINT_SEPARATOR)]
        return [key for key in keys if key][:8]

    def ends_at_bottom(self, lines: list[str], last: int) -> bool:
        """A block of choices ending at line `last` is the live one: below it only blank lines, chrome and a
        footer, the footer right under the block (blank and chrome lines between: a scroll hint, "↑ 4 more
        lines"), within `bottom_lines`."""
        rest = [i for i in range(last + 1, len(lines)) if lines[i].strip() and not self.is_chrome(lines[i])]
        if not rest:
            return self.quiet_below(lines, last)
        end = self.footer_ends(lines, rest[0])
        return end is not None and rest[0] - last <= self.config.bottom_lines and self.quiet_below(lines, end)
