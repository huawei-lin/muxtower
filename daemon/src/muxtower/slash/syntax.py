"""What is a slash command, everywhere muxtower asks (one rule; the app's `isSlashCommand` says the same): text whose
first character, after any whitespace (spaces, tabs, line breaks) and invisible format characters (Unicode Cf: a
byte-order mark, zero-width spaces and joiners, part of which a JavaScript `trim()` takes off), is "/", followed by
one word (no whitespace, no further "/") and then whitespace or the end. So `/compact`, `  /model opus` and
`\\n/clear` are commands, and so is `/compact` with more lines under it; a path (`/srv/x`) is none, and neither is
text that only has a line starting with "/" further down (a `/**` line in a pasted diff): an agent whose prompt takes
a message of several lines as one prompt takes it as a command only by its start.

Leading whitespace and format characters count as nothing, the safe reading: muxtower itself trims a message before
it asks (the owner's memory here, `slash_via_terminal`, the app), and an agent's prompt may trim too, so `  /clear`
is taken for `/clear`, never let through as prose. Whether a runtime's prompt takes a message of several lines as
one, and so whether only the start counts for the guard on others' text, is the runtime's own
(`paste_is_one_prompt`, `sessions/shell_prefix.py`). Linear on any text."""

import re
import unicodedata

# `/word`, then whitespace or the end.
COMMAND_START = re.compile(r"/([^\s/]+)(?:\s|$)")
SCAN = 200  # characters of the start looked at: a command word is at most 64 (`slash/models.py`)


def _blank(char: str) -> bool:
    return char.isspace() or unicodedata.category(char) == "Cf"


def lead_off(text: str) -> str:
    """`text` without its leading whitespace and format characters (Cf)."""
    i = 0
    while i < len(text) and _blank(text[i]):
        i += 1
    return text[i:]


def command_word(text: str, compat: bool = True) -> str | None:
    """The command word of `text` when it is a slash command (see above), else None. `compat`: its start read in
    NFKC form, so a full-width "／" (a CJK input method's) reads as "/": for the guard on others' text, which refuses
    more rather than less; the owner's own text is taken as typed."""
    start = lead_off(text)[:SCAN]
    if compat:
        start = lead_off(unicodedata.normalize("NFKC", start))
    found = COMMAND_START.match(start)
    return found[1] if found else None
