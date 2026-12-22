"""Where things are on an agent's screen, found by what lines are, never by how many there are (`[layout]` of a runtime
file): the block at the bottom (the input box, or a menu drawn the same way), and the last item of the conversation
above it. The same words read the same at any width or height, however long the draft, the status bar or the error.

A line that fits nothing means "not known", not a guess: no input box, then."""

from dataclasses import dataclass

from pydantic import BaseModel, field_validator

from muxtower.matching import TIMED_OUT
from muxtower.runtimes.patterns import MULTILINE, ScreenPattern


class LayoutConfig(BaseModel):
    """`bottom`, `under`, `closing`, `above`, `draft` and `item` are matched at the start of one line each; `composer`,
    `not_composer`, `typed` and `aside` against a whole block, where a wrapped line's break is any other space."""

    bottom: str  # the line the block at the bottom opens with: the last such line
    # What every line below it (below `closing`, with one) looks like, down to the last: else it is no block at the
    # bottom.
    under: str
    # For a box with an edge under it: that line. What is below it is the status bar (`RuleConfig.status_bar`).
    closing: str | None = None
    above: str | None = None  # with `closing`: the line right above the box, no part of the conversation
    draft: str = r"[ \t]|$"  # with `closing`: the lines between the box's first and its edge
    composer: str  # matched at the block's start: it is the input box
    not_composer: str | None = None  # searched in the block: a dialog drawn like one (a cursor on a choice, its keys)
    # What is typed in that block, group 1, matched at its start: read whatever it says, a dialog's words too. Without
    # it, `SubmitConfig.box` finds it.
    typed: str | None = None
    item: str  # the line an item of the conversation starts with
    aside: str | None = None  # matched at an item's start: no item, drawn like one (messages waiting to be sent)

    @field_validator(
        "bottom", "under", "closing", "above", "draft", "composer", "not_composer", "typed", "item", "aside"
    )
    @classmethod
    def not_empty(cls, pattern: str | None) -> str | None:
        if pattern == "":
            raise ValueError("an empty pattern fits every line")
        return pattern


@dataclass(frozen=True)
class Read:
    composer: int | None  # the line the input box starts on; None: it does not show, or that is not known
    last_item: list[str]  # the conversation's last item, down to what is no part of it; its end, where it starts above
    status: list[str] | None = None  # what is under the box's edge; None: no box, or one that has none


def _fits(pattern: ScreenPattern, text: str) -> bool:
    found = pattern.match(text)
    return found is not None and found is not TIMED_OUT


class Layout:
    def __init__(self, runtime: str, config: LayoutConfig) -> None:
        def one(field: str, pattern: str) -> ScreenPattern:
            return ScreenPattern(f"{runtime}: layout.{field}", pattern, MULTILINE)

        self.bottom, self.under = one("bottom", config.bottom), one("under", config.under)
        self.composer, self.item = one("composer", config.composer), one("item", config.item)
        self.not_composer = one("not_composer", config.not_composer) if config.not_composer else None
        self.closing = one("closing", config.closing) if config.closing else None
        self.above = one("above", config.above) if config.above else None
        self.draft = one("draft", config.draft)
        self.typed = one("typed", config.typed) if config.typed else None
        self.aside = one("aside", config.aside) if config.aside else None

    def patterns(self) -> list[ScreenPattern]:
        found = [self.bottom, self.under, self.composer, self.item, self.not_composer, self.typed, self.aside]
        found += [self.closing, self.above, self.draft]
        return [p for p in found if p is not None]

    def read(self, lines: list[str]) -> Read:
        block = self.block(lines)
        composer = block if block is not None and self._is_composer("\n".join(lines[block:])) else None
        if block is None or self.closing is None:
            return Read(composer, self._last_item(lines[:block]))
        edge = next(at for at in range(block, len(lines)) if _fits(self.closing, lines[at]))
        return Read(composer, self._last_item(lines[: block - 1 if self.above else block]), lines[edge + 1 :])

    def block(self, lines: list[str]) -> int | None:
        """The line the block at the bottom starts on: the input box, or what is drawn like one."""
        if self.closing is not None:
            return self._framed(lines, self.closing)
        for at in range(len(lines) - 1, -1, -1):
            if _fits(self.bottom, lines[at]):
                return at
            if not _fits(self.under, lines[at]):
                return None
        return None

    def _framed(self, lines: list[str], closing: ScreenPattern) -> int | None:
        """From the last edge up to the line the box opens with, over edges in the status bar."""
        edge: int | None = None
        for at in range(len(lines) - 1, -1, -1):
            if _fits(closing, lines[at]):
                edge = at
            elif edge is None:
                if not _fits(self.under, lines[at]):
                    return None
            elif _fits(self.bottom, lines[at]):
                if not all(_fits(self.draft, line) for line in lines[at + 1 : edge]):
                    return None
                if self.above is None or (at > 0 and _fits(self.above, lines[at - 1])):
                    return at
                if not _fits(self.draft, lines[at]):  # a box whose every line looks alike goes on above
                    return None
        return None

    def _is_composer(self, block: str) -> bool:
        if not _fits(self.composer, block):
            return False
        return self.not_composer is None or self.not_composer.search(block) is None  # out of time: not known

    def _last_item(self, lines: list[str]) -> list[str]:
        end = len(lines)
        for at in range(len(lines) - 1, -1, -1):
            if not _fits(self.item, lines[at]):
                continue
            if self.aside is None or not _fits(self.aside, "\n".join(lines[at:end])):
                return lines[at:end]
            end = at
        return lines[:end]
