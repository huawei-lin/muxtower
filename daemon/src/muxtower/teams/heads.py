"""The head muxtower puts on what one session hands or writes to another: `[muxtower task from <label>] …`
(`send_task`, `tasks.py`) and `[muxtower message from <label>]\\n…` (`send_message`, `mcp/sender.py`). The
label is the daemon's, from the caller's identity (a head the text brings is dropped before), so a prompt
that opens with one is a teammate's (or an agent's on a device token), never the owner's own words.

Written and read here, so the two agree: the conversation tells the owner's prompts from teammates' by it
(`ConversationItem.team`). A head whose label names no session and no device (a trigger's, the owner's
Inbox handing an item over) is not a teammate's.

A head ends at the first "]" followed by a space, a new line or the end (a task's words follow on its line,
a message's on the next), so a name with a "]" in it reads whole. Every writer drops the heads a text brings
(`strip_brought`) before it puts its own first: what a text says of its sender is never read as a head."""

import re
from dataclasses import dataclass
from typing import Literal

TASK = "[muxtower task from"
MESSAGE = "[muxtower message from"
DEVICE = "(a device, not a session)"
NO_ROLE = "no role"

_END = r"\](?=[ \t\n]|$)[ \t]*\n?"  # a head's "]": the first followed by a space, a new line or the end
_HEAD = re.compile(rf"^\[muxtower (?P<via>task|message) from (?P<label>[^\n]*?){_END}")
_BROUGHT = re.compile(rf"^(?:\[muxtower (?:task|message) from [^\n]*?{_END})+")
_SESSION = re.compile(r"^(?P<who>.+) · (?P<id>[^\s·\]]+)$")
_NAMED = re.compile(r"^(?P<name>.*?) \((?P<role>.*)\)$")


def session_label(name: str | None, role: str | None, session_id: str) -> str:
    return f"{name or session_id} ({role or NO_ROLE}) · {session_id}"


def device_label(device: str) -> str:
    return f"{device} {DEVICE}"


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
    return read_head(f"{TASK} {label}] .") is not None


def read_head(text: str | None) -> Head | None:
    """Who a prompt is from, when it opens with a teammate's head; None for anything else."""
    if not text or not text.startswith("[muxtower "):
        return None
    head = _HEAD.match(text)
    if head is None:
        return None
    via: Literal["task", "message"] = "task" if head["via"] == "task" else "message"
    label = head["label"]
    if label.endswith(f" {DEVICE}"):
        device = label.removesuffix(f" {DEVICE}").strip()
        return Head(via, device, None, None, head.end()) if device else None
    session = _SESSION.match(label)
    if session is None:
        return None
    named = _NAMED.match(session["who"])
    name, role = (named["name"], named["role"]) if named else (session["who"], None)
    return Head(via, name or session["id"], None if role in (None, NO_ROLE) else role, session["id"], head.end())
