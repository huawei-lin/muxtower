"""Every head muxtower puts on a prompt it types into a session that is not the owner's own words:
- a teammate's: `[muxtower task from <label>] …` (`send_task`, `tasks.py`) and `[muxtower message from
  <label>]\\n…` (`send_message`, `mcp/sender.py`), the label the daemon's, from the caller's identity;
- an event: `[muxtower event #N · time] …` (a watched session's, `sessions/watches.py`, and the concierge's,
  `concierge/events.py`), and `[muxtower events] …` (the concierge's catch-up line);
- a trigger's delivery: `[trigger <name>] …` (`triggers/framing.py`, sent as a task with that label), and the
  first prompt of a session a trigger starts;
- Todo's weekly reminder to the concierge: a task from `REMINDER`, read as an event.

Written, read and stripped here, so they agree: the conversation tells the owner's prompts from everything
else by them (`ConversationItem.team`, with its `kind`). A task head whose label names no session, no device
and no trigger (the owner's Todo handing an item over) is the owner's own words.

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
from datetime import datetime
from typing import Literal

Kind = Literal["teammate", "event", "trigger"]

TASK = "[muxtower task from"
MESSAGE = "[muxtower message from"
EVENT = "[muxtower event"
EVENT_LABEL = "muxtower"  # who an event is from, as the conversation says it
REMINDER = "muxtower (Todo reminder)"  # Todo's weekly nudge to the concierge: muxtower's, not the owner's
TRIGGER_NAME = r"[a-z0-9][a-z0-9_-]{0,47}"  # a trigger's name (`triggers/models.py` NAME)
DEVICE = "(a device, not a session)"
NO_ROLE = "no role"

_END = r"\](?=[ \t\n]|$)[ \t]*\n?"  # a head's "]": the first unescaped one followed by a space, a new line or the end
_LABEL = r"(?:\\.|[^\\\n])*?"  # a label: escapes ("\]") taken whole
_HEAD = re.compile(rf"^\[muxtower (?P<via>task|message) from (?P<label>{_LABEL}){_END}")
# "[muxtower event #19 · 2026-12-11 09:30 UTC]", "[muxtower events]"
_EVENT = r"\[muxtower events?(?: #\d+ · [^\]\n]*)?"
_TRIGGER = rf"\[trigger (?P<trigger>{TRIGGER_NAME})"
_EVENT_HEAD = re.compile(rf"^{_EVENT}{_END}")
_TRIGGER_HEAD = re.compile(rf"^{_TRIGGER}{_END}")
_TRIGGER_LABEL = re.compile(rf"^trigger (?P<trigger>{TRIGGER_NAME})$")
_BROUGHT = re.compile(
    rf"^(?:(?:\[muxtower (?:task|message) from {_LABEL}|{_EVENT}|\[trigger {TRIGGER_NAME}){_END}[ \t]*)+"
)
_SESSION = re.compile(r"^(?P<who>.+) · (?P<id>[^\s·\]]+)$")
_UNESCAPE = re.compile(r"\\([\\\]])")


def session_label(name: str | None, role: str | None, session_id: str) -> str:
    """Who a session is, readable: kept as a task's `from_label`, written in a head through `head_label`."""
    return f"{name or session_id} ({role or NO_ROLE}) · {session_id}"


def device_label(device: str) -> str:
    return f"{device} {DEVICE}"


def trigger_label(name: str) -> str:
    """Who a trigger's delivery is from, as its task's `from_label` keeps it."""
    return f"trigger {name}"


def trigger_head(name: str) -> str:
    """A trigger's delivery opens with it (the text says who it is from, so its task is not headed again)."""
    return f"[{trigger_label(name)}]"


def event_head(number: int, at: datetime) -> str:
    return f"{EVENT} #{number} · {at.astimezone():%Y-%m-%d %H:%M %Z}]"


def events_head() -> str:
    """The concierge's line on the events it was not sent one by one."""
    return f"{EVENT}s]"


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
    name: str  # a teammate: its session's name or the device; an event: EVENT_LABEL; a trigger: its name
    role: str | None
    session_id: str | None  # None: an agent on a device's token, an event or a trigger
    body_at: int  # where the words themselves start in the text
    kind: Kind = "teammate"


def strip_brought(text: str, given: str | None = None) -> str:
    """The text without the heads it brings itself (pasted, relayed or made up: a teammate's, an event's, a
    trigger's): the writer puts the real one. `given`: the label a caller gave (a trigger's), whose own head
    opening the text is the daemon's and is kept."""
    if given is not None and text.startswith(f"[{head_label(given)}]"):
        return text
    return _BROUGHT.sub("", text)


def names_sender(label: str) -> bool:
    """Whether a head with this label would say a session or a device sent it (a trigger's, Todo's: no)."""
    head = read_head(f"{TASK} {head_label(label)}] .")
    return head is not None and head.kind == "teammate"


def read_head(text: str | None) -> Head | None:
    """Who a prompt is from, when it opens with one of muxtower's heads (a teammate's, an event's, a
    trigger's); None for anything else: the owner's own words."""
    if not text or not text.startswith("["):
        return None
    if event := _EVENT_HEAD.match(text):
        return Head("message", EVENT_LABEL, None, None, event.end(), "event")
    if trigger := _TRIGGER_HEAD.match(text):
        return Head("task", trigger["trigger"], None, None, trigger.end(), "trigger")
    head = _HEAD.match(text)
    if head is None:
        return None
    via: Literal["task", "message"] = "task" if head["via"] == "task" else "message"
    label = _UNESCAPE.sub(r"\1", head["label"])
    if label.endswith(f" {DEVICE}"):
        device = label.removesuffix(f" {DEVICE}")
        return Head(via, device, None, None, head.end()) if device else None
    if trigger := _TRIGGER_LABEL.match(label):  # a trigger's task, headed
        return Head(via, trigger["trigger"], None, None, head.end(), "trigger")
    if label in (REMINDER, "muxtower (Inbox reminder)"):  # old reminders in saved conversations
        return Head(via, EVENT_LABEL, None, None, head.end(), "event")
    session = _SESSION.match(label)
    if session is None:
        return None
    name, role = _named(session["who"])
    return Head(via, name or session["id"], None if role in (None, NO_ROLE) else role, session["id"], head.end())
