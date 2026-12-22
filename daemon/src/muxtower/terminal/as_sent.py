"""What of a message goes into a pane: its words, never a control sequence. Taken before anything is noted of the
message (`typed_messages.py`) and before others' text is checked (`sessions/shell_prefix.py`), so what is looked for
in the input box, and what was checked, is what its agent gets."""

import re

PASTE_MARKERS = re.compile(r"\x1b\[20[01]~")  # one inside a paste would end it, and the rest be keys
# Any other C0 or C1 control character but a tab and line breaks: a shortcut when typed, nothing an input box draws.
CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def as_sent(text: str) -> str:
    """`text` without paste markers and control characters. One pass is enough: a marker that taking out another put
    together loses its Escape, and is plain words."""
    return CONTROLS.sub("", PASTE_MARKERS.sub("", text))
