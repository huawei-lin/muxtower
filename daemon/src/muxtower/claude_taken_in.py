"""Which messages of a controller (claude.ai, the apps, muxtower) Claude Code has taken in (pure; no I/O).

A controller's message is in Remote Control's log once sent; Claude Code may still hold it: queued behind what it
is doing, or, in the desktop app, until the owner picks Deliver. It is waiting until a piece of evidence says it went
in. When in doubt it did: a label gone a little early costs less than offering to send again what the agent has.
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
# was seen naming some does too, until the next `init`. The cost: a turn of that one that names none (a background task
# started it) takes in a message the owner denied.
NAMES_MESSAGES = "msg_lifecycle_v1"


@dataclass
class Waiting:
    """A controller's message not known to be taken in (its item is `pending`)."""

    uuid: str
    item_seq: int
    text: str
    at: datetime | None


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
    """A Claude Code that names no messages says something: it cannot say which went in, so all did."""

    def takes(self, waiting: list[Waiting]) -> list[Waiting]:
        return list(waiting)


def named(payload: dict[str, Any]) -> frozenset[str]:
    """The messages an event says its turn is for (none: it does not say)."""
    many = payload.get("user_message_uuids")
    uuids = [*(many if isinstance(many, list) else []), payload.get("user_message_uuid")]
    return frozenset(str(u) for u in uuids if u)


@dataclass
class TakenIn:
    waiting: list[Waiting] = field(default_factory=list)  # oldest first
    _sent: set[str] = field(default_factory=set)  # every controller's message, by uuid
    _names: bool = False  # this Claude Code names the messages of its turns (NAMES_MESSAGES)

    def sent(self, uuid: str, item_seq: int, text: str, at: datetime | None) -> None:
        self.waiting.append(Waiting(uuid, item_seq, text, at))
        self._sent.add(uuid)

    def _take(self, evidence: Evidence) -> list[Waiting]:
        taken = evidence.takes(self.waiting)
        self.waiting = [w for w in self.waiting if w not in taken]
        return taken

    def repeated(self, copy: Repeated) -> list[Waiting] | None:
        """A message Claude Code wrote: the ones it shows were taken in; None when it is a message of its own."""
        taken = self._take(copy)
        return taken if taken or copy.uuid in self._sent else None

    def read(self, payload: dict[str, Any]) -> list[Waiting]:
        """An event Claude Code wrote: the messages it shows were taken in."""
        uuids = named(payload)
        if payload.get("subtype") == "init":
            self._names = NAMES_MESSAGES in (payload.get("capabilities") or [])
        self._names = self._names or bool(uuids)
        taken = self._take(Named(uuids))
        if payload.get("type") == "assistant" and not self._names:
            taken += self._take(Answered())
        return taken
