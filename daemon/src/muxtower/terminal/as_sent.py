"""What of a message goes into a pane: its words, never a control sequence. Taken before anything is noted of the
message (`typed_messages.py`) and before others' text is checked (`sessions/shell_prefix.py`), so what is looked for
in the input box, and what was checked, is what its agent gets."""

import re

PASTE_MARKERS = re.compile(r"\x1b\[20[01]~")  # one inside a paste would end it, and the rest be keys
# Any other C0 or C1 control character but a tab and line breaks: a shortcut when typed, nothing an input box draws.
CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


TYPE_UP_TO = 200  # characters of a single printable ASCII line typed as keys; other text is pasted
PASTE_SECONDS = 0.3  # for the agent to take a paste in before what follows


def is_pasted(text: str) -> bool:
    """Whether `text` (`as_sent`) goes as one bracketed paste, not as key presses: the one place that decides it.
    Typed, a new line is an Enter (Claude Code kept only the last lines of a long message), a tab completes, and a
    character macOS types with Option (“ is Option+[, ‘ Option+], µ Option+m) is taken by some agents for that
    Alt shortcut, and the letters after it for keys of the panel it opened."""
    return len(text) > TYPE_UP_TO or not (text.isascii() and text.isprintable())


def as_sent(text: str) -> str:
    """`text` without paste markers and control characters. One pass is enough: a marker that taking out another put
    together loses its Escape, and is plain words."""
    return CONTROLS.sub("", PASTE_MARKERS.sub("", text))
