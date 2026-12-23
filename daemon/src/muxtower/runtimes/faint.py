"""Read the faint text of an ANSI span, optionally under a cursor on its first grapheme."""

import re

from muxtower.matching import BoundedPattern

_RUN = re.compile(r"\x1b\[([0-9;]*)m([^\x1b]*)")
_GRAPHEME = BoundedPattern(r"\X\Z")


def is_faint(span: str) -> bool:
    """Require visible faint text all the way to the end. A cursor alone, or an attribute
    turned off again before any text, is no evidence. Unknown escapes keep the draft."""
    dim = inverse = cursor = seen = False
    pos = 0
    while pos < len(span):
        run = _RUN.match(span, pos)
        if not run:
            return False
        pos = run.end()
        codes = iter(run[1].split(";"))
        for param in codes:
            code = param.lstrip("0") or "0"
            if code in ("38", "48", "58"):
                # The mode and colour components can themselves be 2 or 7.
                mode = next(codes, None)
                if mode not in ("2", "5"):
                    return False
                for _ in range(3 if mode == "2" else 1):
                    if not next(codes, ""):
                        return False
            elif code == "0":
                dim = inverse = False
            elif code in ("2", "22"):
                dim = code == "2"
            elif code in ("7", "27"):
                inverse = code == "7"
        text = run[2]
        if not text:
            continue
        if inverse:
            if cursor or seen or not text.strip() or not _GRAPHEME.match(text):
                return False
            cursor = True
        elif not dim:
            if text.strip():
                return False
        elif text.strip():
            seen = True
    return seen
