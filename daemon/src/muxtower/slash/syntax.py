"""What is a slash command, everywhere muxtower asks (one rule; the app's `isSlashCommand` says the same): text whose
first character, after any whitespace (spaces, tabs, line breaks), is "/", followed by one word (no whitespace, no
further "/") and then whitespace or the end. So `/compact`, `  /model opus` and `\\n/clear` are commands, and so is
`/compact` with more lines under it; a path (`/srv/x`) is none, and neither is text that only has a line starting
with "/" further down (a `/**` line in a pasted diff): an agent takes a message as a command only by its start.

Leading whitespace counts as nothing, the safe reading: muxtower itself trims a message before it asks (the owner's
memory here, `slash_via_terminal`, the app), and an agent's prompt may trim too, so `  /clear` is taken for
`/clear`, never let through as prose. A text that holds a control character (an Escape, Ctrl-U, a lone carriage
return) can start a prompt of its own past its start: the guard on others' text looks at each piece then
(`sessions/shell_prefix.py`). Linear on any text."""

import re
import unicodedata

# `/word`, then whitespace or the end.
COMMAND_START = re.compile(r"/([^\s/]+)(?:\s|$)")
SCAN = 200  # characters of the start looked at: a command word is at most 64 (`slash/models.py`)


def command_word(text: str, compat: bool = True) -> str | None:
    """The command word of `text` when it is a slash command (see above), else None. `compat`: its start read in
    NFKC form, so a full-width "／" (a CJK input method's) reads as "/": for the guard on others' text, which refuses
    more rather than less; the owner's own text is taken as typed."""
    start = text.lstrip()[:SCAN]
    if compat:
        start = unicodedata.normalize("NFKC", start).lstrip()
    found = COMMAND_START.match(start)
    return found[1] if found else None
