"""The head muxtower puts on what one session hands or writes to another: `[muxtower task from <label>] …`
(`send_task`, `tasks.py`) and `[muxtower message from <label>]\\n…` (`send_message`, `mcp/sender.py`). The
label is the daemon's, from the caller's identity (a head the text brings is dropped before), so a prompt
that opens with one is a teammate's (or an agent's on a device token), never the owner's own words.

Written and read here, so the two agree: the conversation tells the owner's prompts from teammates' by it
(`ConversationItem.team`). A head whose label names no session and no device (a trigger's, the owner's
Inbox handing an item over) is not a teammate's.

A head ends at the first "]" followed by a space, a new line or the end (a task's words follow on its line,
a message's on the next). Any name works: a label is kept readable ("[WIP] invoices (reviews) · s1", in the
task record, `my_team`, the audit), and only where a head is written (`head_label`) does each "]" and "\\" in it
get a backslash before it, so nothing in a name or role ends the head early; `read_head` undoes it and takes
the role as the balanced "(…)" at the label's end, so a name with " (" in it reads whole. A label from a
muxtower that did not escape reads the same way. Every writer
drops the heads a text brings (`strip_brought`) before it puts its own first: what a text says of its sender is
never read as a head."""

import re
from dataclasses import dataclass
from typing import Literal

TASK = "[muxtower task from"
MESSAGE = "[muxtower message from"
DEVICE = "(a device, not a session)"
NO_ROLE = "no role"

_END = r"\](?=[ \t\n]|$)[ \t]*\n?"  # a head's "]": the first unescaped one followed by a space, a new line or the end
_LABEL = r"(?:\\.|[^\\\n])*?"  # a label: escapes ("\]") taken whole
_HEAD = re.compile(rf"^\[muxtower (?P<via>task|message) from (?P<label>{_LABEL}){_END}")
_BROUGHT = re.compile(rf"^(?:\[muxtower (?:task|message) from {_LABEL}{_END})+")
_SESSION = re.compile(r"^(?P<who>.+) · (?P<id>[^\s·\]]+)$")
_UNESCAPE = re.compile(r"\\([\\\]])")


def session_label(name: str | None, role: str | None, session_id: str) -> str:
    """Who a session is, readable: kept as a task's `from_label`, written in a head through `head_label`."""
    return f"{name or session_id} ({role or NO_ROLE}) · {session_id}"


def device_label(device: str) -> str:
    return f"{device} {DEVICE}"


def head_label(label: str) -> str:
    """A label as a head writes it: a backslash before each "]" and "\\", so none ends the head early."""
    return label.replace("\\", "\\\\").replace("]", "\\]")


def _named(who: str) -> tuple[str, str | None]:
    """A session's name and role from "<name> (<role>)": the role is the balanced "(…)" at the end."""
    if not who.endswith(")"):
        return who, None
    depth = 0
    for i in range(len(who) - 1, -1, -1):
        depth += {")": 1, "(": -1}.get(who[i], 0)
        if depth == 0:
            return (who[: i - 1], who[i + 1 : -1]) if who[i - 1 : i + 1] == " (" else (who, None)
    return who, None


@dataclass(frozen=True)
class Head:
    via: Literal["task", "message"]
    name: str
    role: str | None
    session_id: str | None  # None: an agent on a device's token
    body_at: int  # where the words themselves start in the text


def strip_brought(text: str) -> str:
    """The text without the heads it brings itself (pasted, relayed or made up): the writer puts the real one."""
    return _BROUGHT.sub("", text)


def names_sender(label: str) -> bool:
    """Whether a head with this label would say a session or a device sent it (a trigger's, the Inbox's: no)."""
    return read_head(f"{TASK} {head_label(label)}] .") is not None


def read_head(text: str | None) -> Head | None:
    """Who a prompt is from, when it opens with a teammate's head; None for anything else."""
    if not text or not text.startswith("[muxtower "):
        return None
    head = _HEAD.match(text)
    if head is None:
        return None
    via: Literal["task", "message"] = "task" if head["via"] == "task" else "message"
    label = _UNESCAPE.sub(r"\1", head["label"])
    if label.endswith(f" {DEVICE}"):
        device = label.removesuffix(f" {DEVICE}")
        return Head(via, device, None, None, head.end()) if device else None
    session = _SESSION.match(label)
    if session is None:
        return None
    name, role = _named(session["who"])
    return Head(via, name or session["id"], None if role in (None, NO_ROLE) else role, session["id"], head.end())
