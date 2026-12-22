"""The same screen laid out another way: its width, its height, how long the draft is and what the status bar shows. A
rule that reads a screen must say the same of all of them; one that counts lines or columns does not."""

import re
import textwrap
from collections.abc import Iterator

WIDTHS = (24, 40, 60, 80, 120, 200)
HEIGHTS = (12, 24, 50, 200)  # the pane's; what does not fit has scrolled off the top
DRAFTS = (1, 2, 5, 15)
STATUS = (0, 1, 2, 6)


def wrapped(text: str, width: int, rest: str = "") -> list[str]:
    """`text` as an agent wraps it: what follows its first line starts with `rest`."""
    out: list[str] = []
    for line in text.splitlines():
        out += textwrap.wrap(line, width, subsequent_indent=rest, break_long_words=True) or [""]
    return out


def reflowed(screen: str, width: int) -> str:
    """A captured screen in a narrower pane: each line drawn again with its own indent, a rule cut short."""
    out: list[str] = []
    for line in screen.splitlines():
        if len(line) <= width:
            out.append(line)
        elif re.fullmatch(r"\s*─+\s*", line):
            out.append(line[:width])
        else:
            out += wrapped(line, width, re.match(r"\s*", line)[0] or "  ")  # type: ignore[index]
    return "\n".join(out)


def cut(line: str, width: int) -> str:
    """A line an agent draws as one, whatever the width: cut at the pane's edge."""
    return line if len(line) <= width else line[: width - 1].rstrip() + "…"


def cropped(screen: str, height: int) -> str:
    return "\n".join(screen.splitlines()[-height:])


def drawn(above: list[str], composer: str, indent: str, tail: int) -> Iterator[tuple[str, str]]:
    """(what it is, the screen) for the conversation `above` a composer opening with `composer`, over every draft,
    status bar, gap and height that still shows its last `tail` lines."""
    for draft in DRAFTS:
        for status in STATUS:
            for gap in (1, 12):
                lines = [
                    *above,
                    *[""] * gap,
                    f"{composer}draft 0",
                    *[f"{indent}draft {n}" for n in range(1, draft)],
                    "",
                ]
                lines += [f"{indent}status {n}" for n in range(status)]
                for height in HEIGHTS:
                    if height >= len(lines) - len(above) + tail:
                        yield (
                            f"draft={draft} status={status} gap={gap} height={height}",
                            cropped("\n".join(lines), height),
                        )


BARS = ("", "  one", "  one\n  two\n  three\n  four\n  five\n  six")  # what the owner's own status line adds


def boxed(runtime: str, above: list[str], width: int, bar: str, draft: str | None) -> Iterator[tuple[str, str, int]]:
    """(what it is, the screen, how many lines are under `above`) for a box with an edge, as the runtime draws it:
    `bar` in its status bar, over every draft (or the one given), gap and lines of the owner's status line."""
    rule = "─" * width
    for size in DRAFTS if draft is None else (1,):
        text = "\n".join(f"draft {n}" for n in range(size)) if draft is None else draft
        for gap in (0, 12):
            for own in BARS:
                if runtime == "opencode":
                    typed = [f"  ┃  {line}" for line in ["", *text.splitlines(), "", "Build"]]
                    box = [*typed, "  ╹" + "▀" * (width - 3)]
                else:
                    first = "❯ " if runtime == "claude-code" else "> "
                    lines = wrapped(text, width - 2) or [""]
                    box = [rule, first + lines[0], *(f"  {line}" for line in lines[1:]), rule]
                # A status line is cut at the pane's edge, not wrapped.
                status = [line[:width] for line in [*bar.splitlines(), *own.splitlines()]]
                under = [*[""] * gap, *box, *status]
                yield f"draft={size} gap={gap} bar={len(own)}", "\n".join([*above, *under]).rstrip(), len(under)
