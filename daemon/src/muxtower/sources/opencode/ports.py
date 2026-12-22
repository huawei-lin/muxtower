"""What a linked server's client does: the one seam between muxtower and the network (`client.py`), faked in tests."""

from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from muxtower.hooks.linked import LinkedEvent
    from muxtower.sessions.models import ConversationItem
    from muxtower.terminal.models import ImageInput

REQUEST_SECONDS = 5.0  # each request, a resync's included


@dataclass(frozen=True)
class Event:
    """One event of the server's stream: its type, its properties, and the folder (project) it is about."""

    type: str
    properties: dict[str, Any] = field(default_factory=dict)
    directory: str | None = None


class Resync(Exception):  # noqa: N818 - a signal, not a failure
    """The server's state was reset under the link (its instance was disposed): connect again, which resyncs."""


class ServerPort(Protocol):
    def request(self, method: str, path: str, body: object | None = None, timeout: float = REQUEST_SECONDS) -> Any:
        """The answer's JSON (None for an empty one). Unavailable, Conflict or NotFound, each with a fixed text."""
        ...

    def events(self) -> AbstractContextManager[Iterator[Event]]:
        """The event stream, open while in the `with`: iterating it waits for the next event; a stream silent past
        its heartbeat timeout, closed, or refused raises Unavailable."""
        ...

    def close(self) -> None: ...


class Tracker(Protocol):
    """What one server says about its pane, kept, its events translated (`hooks/linked.py`); one per link, used
    from its link's thread."""

    current: str | None  # the agent's own session the pane shows, as far as the server says
    activity: int  # counts the server's signs of a session at work or started (each may set `current`)

    def event(self, event: Event) -> "list[LinkedEvent]":
        """What `event` says of the pane's session; Resync when the server's state was reset."""
        ...

    def resync(self, client: ServerPort) -> "list[LinkedEvent]":
        """Blocking. The server's state read again; the pane's session's state as events."""
        ...

    def reset(self) -> None:
        """The link went down: what it said no longer holds."""
        ...

    def adopt(self, session_id: str) -> None:
        """`session_id` was the pane's own before (its record says, from an earlier link to the same server: after
        muxtower restarted): it may be current again, and is until the server says otherwise."""
        ...

    def pushes(self, event: "LinkedEvent") -> bool:
        """Whether entering attention for `event` is news (once per request)."""
        ...

    def shown_request(self) -> str | None:
        """The id of the request the pane's session waits on now, if any."""
        ...

    def busy_session(self) -> str | None:
        """The agent's own session that works now (the current one or a subagent of it), if any."""
        ...

    def forget(self, request_id: str) -> None:
        """The request was answered here (or is gone): no longer pending."""
        ...

    want_load: str | None  # a session switched to whose conversation is not read yet (`load` reads it)

    def load(self, client: ServerPort) -> None:
        """Blocking. The current session's conversation read whole."""
        ...

    def has_news(self) -> tuple[bool, bool]:
        """(whether items are new or changed since last taken, whether only streamed text changed)."""
        ...

    def take_news(self) -> "tuple[str | None, list[ConversationItem], bool]":
        """(its thread, items new or changed since last taken, whether only streamed text changed)."""
        ...

    def conversation(self, after: int, limit: int) -> "tuple[str | None, list[ConversationItem], int]":
        """(its thread, the items after `after`, the latest seq)."""
        ...

    @property
    def numbering(self) -> str | None:
        """Which run of numbers those seqs are of (`Conversation.numbering`)."""
        ...

    def image(self, seq: int, index: int) -> str | None:
        """The base64 of an image an item shows inline."""
        ...


class LinkedActions(Protocol):
    """What muxtower does on a linked server (each call given a client made after the owner check)."""

    def approve(
        self, client: ServerPort, request_id: str, option: str | None, answers: list[list[str]] | None,
        typed: list[str | None] | None = None,
    ) -> str | None:  # fmt: skip
        """Answers the request as the server lists it now; the option answered (None: answers). Conflict when it
        is gone."""
        ...

    def deny(self, client: ServerPort, request_id: str) -> None: ...
    def abort(self, client: ServerPort, session: str) -> None: ...
    def prompt(self, client: ServerPort, session: str, text: str, images: "list[ImageInput] | None") -> None: ...
