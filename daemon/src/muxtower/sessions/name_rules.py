"""A session's name holds no control character and no line or paragraph separator, from anyone, the owner
included. A name is typed into its agent (`sessions/titles.py`: `/rename <name>`), and a control character
typed there can empty the input box or send it (Ctrl-U, Escape, a carriage return), so what follows would
start a prompt of its own: `x\\x15!cmd` would run a shell command (`sessions/shell_prefix.py`)."""

import re
from typing import Annotated

from pydantic import AfterValidator

# A tab is whitespace, as `sessions/shell_prefix.py` reads it: a rename types the name on one line, its runs of
# whitespace one space (`titles._line`).
CONTROLS = re.compile(r"[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]")


def plain_name(value: str | None) -> str | None:
    if value is not None and CONTROLS.search(value):
        raise ValueError("a name holds no control characters or line breaks")
    return value


SessionName = Annotated[str, AfterValidator(plain_name)]


def cleaned(name: str | None) -> str | None:
    """A name from elsewhere (a Remote Control title) made one: each control character a space, on one line."""
    if name is None:
        return None
    return " ".join(CONTROLS.sub(" ", name).split()) or None
