"""Which messages of a controller (claude.ai, the apps, muxtower) Claude Code has taken in (pure; no I/O).

A controller's message is in Remote Control's log once sent; Claude Code may still hold it: queued behind what it
is doing, or, in the desktop app, until the owner picks Deliver. It is waiting until a piece of evidence says it went
in. One never taken in (denied, withdrawn) keeps waiting: a newer message being answered says nothing about it.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol

# How long after a message Claude Code's own copy of it, with exactly its words, is still that message: one held in
# the desktop app waits until the owner is back at that computer. The cost: an "ok" denied there, then typed there
# within this time, is shown as one message, taken in.
REPEAT_WINDOW = timedelta(days=1)
# Whether a Claude Code names the messages of its turns (`user_message_uuids`): its `init` event, written at every
# turn, lists this capability (the terminal's Remote Control does not, and names none). One that does not list it but
# was seen naming some does too, until an `init` lists other capabilities: the session goes on in another Claude Code.
# A turn naming none says nothing: one that a background task started has no message to name.
NAMES_MESSAGES = "msg_lifecycle_v1"


@dataclass
class Waiting:
    """A controller's message not known to be taken in (its item is `pending`)."""

    uuid: str
    item_seq: int
    text: str
    at: datetime | None
    due: bool = False  # what Claude Code says next can be its answer: no step begun before it is still going


class Evidence(Protocol):
    """Something in the log that says messages were taken in."""

    def takes(self, waiting: list[Waiting]) -> list[Waiting]: ...


@dataclass(frozen=True)
class Named:
    """Claude Code says which messages a turn is for."""

    uuids: frozenset[str]

    def takes(self, waiting: list[Waiting]) -> list[Waiting]:
        return [w for w in waiting if w.uuid in self.uuids]


@dataclass(frozen=True)
class Repeated:
    """Claude Code writes a message again as its own: under its uuid, or (delivered by the desktop app) a new one.
    One copy is one message, the oldest with its words."""

    uuid: str
    text: str
    at: datetime | None
    by_words: bool  # it says where the message came from (`origin`): not injected text

    def _is(self, w: Waiting) -> bool:
        near = w.at is not None and self.at is not None and timedelta(0) <= self.at - w.at <= REPEAT_WINDOW
        return self.by_words and w.text == self.text and near

    def takes(self, waiting: list[Waiting]) -> list[Waiting]:
        same = [w for w in waiting if w.uuid == self.uuid] or [w for w in waiting if self._is(w)]
        return same[:1]


@dataclass(frozen=True)
class Answered:
    """A Claude Code that names no messages says something: what was due went in."""

    def takes(self, waiting: list[Waiting]) -> list[Waiting]:
        return [w for w in waiting if w.due]


def named(payload: dict[str, Any]) -> frozenset[str]:
    """The messages an event says its turn is for (none: it does not say, or the turn took none in)."""
    many = payload.get("user_message_uuids")
    uuids = [*(many if isinstance(many, list) else []), payload.get("user_message_uuid")]
    return frozenset(str(u) for u in uuids if u)


def _starts_turn(text: str) -> bool:
    """Not a command (`/rename`), whose turn may have no end in the log."""
    return not text.startswith(("/", "<"))


@dataclass
class TakenIn:
    waiting: list[Waiting] = field(default_factory=list)  # oldest first
    _sent: set[str] = field(default_factory=set)  # every controller's message, by uuid
    _turn: list[Waiting] = field(default_factory=list)  # named by the turn going on: it may still put them back
    _names: bool = False  # this Claude Code names the messages of its turns (NAMES_MESSAGES)
    _capabilities: frozenset[str] | None = None  # as its last `init` listed them
    _busy: bool = False  # a turn is going

    def sent(self, uuid: str, item_seq: int, text: str, at: datetime | None) -> None:
        self.waiting.append(Waiting(uuid, item_seq, text, at, due=not self._busy))
        self._sent.add(uuid)
        self.prompted(text)

    def prompted(self, text: str) -> None:
        """Someone's message, from anywhere: a turn goes on from here to its `result`."""
        self._busy = self._busy or _starts_turn(text)

    def _take(self, evidence: Evidence) -> list[Waiting]:
        taken = evidence.takes(self.waiting)
        self.waiting = [w for w in self.waiting if w not in taken]
        return taken

    def repeated(self, copy: Repeated) -> list[Waiting] | None:
        """A message Claude Code wrote: the ones it shows were taken in; None when it is a message of its own."""
        taken = self._take(copy)
        return taken if taken or copy.uuid in self._sent else None

    def read(self, payload: dict[str, Any]) -> list[Waiting]:
        """An event Claude Code wrote: the messages it says something new about (still in `waiting`: put back)."""
        kind, init = payload.get("type"), payload.get("subtype") == "init"
        uuids = named(payload)
        if init:
            self._started(payload)
        self._names = self._names or bool(uuids)
        changed = self._take(Named(uuids)) if uuids else []
        self._turn += changed
        if kind == "assistant" and not self._names:
            changed += self._take(Answered())
        if kind == "result":
            changed += self._put_back(payload, uuids)
        if kind == "result" or init:
            self._busy = False
        if kind == "result" or init or _has_tool_result(payload):  # what waits goes in with the next step
            for w in self.waiting:
                w.due = True
        return changed

    def _started(self, init: dict[str, Any]) -> None:
        capabilities = frozenset(str(c) for c in init.get("capabilities") or [])
        if self._capabilities is not None and capabilities != self._capabilities:
            self._names = False
        self._capabilities = capabilities
        self._names = self._names or NAMES_MESSAGES in capabilities

    def _put_back(self, result: dict[str, Any], uuids: frozenset[str]) -> list[Waiting]:
        """A turn stopped before its reply may put its message back in the queue: the list of messages in its
        `result` then leaves it out (an empty list, when it was the only one)."""
        turn, self._turn = self._turn, []
        if result.get("subtype") == "success" or not isinstance(result.get("user_message_uuids"), list):
            return []
        back = [w for w in turn if w.uuid not in uuids]
        self.waiting = sorted([*self.waiting, *back], key=lambda w: w.item_seq)
        return back


def _has_tool_result(payload: dict[str, Any]) -> bool:
    content = (payload.get("message") or {}).get("content") if payload.get("type") == "user" else None
    return isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)
