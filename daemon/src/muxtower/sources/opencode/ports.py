"""What a linked server's client does: the one seam between muxtower and the network (`client.py`), faked in tests."""

from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from muxtower.hooks.linked import LinkedEvent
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

    def event(self, event: Event) -> "list[LinkedEvent]":
        """What `event` says of the pane's session; Resync when the server's state was reset."""
        ...

    def resync(self, client: ServerPort) -> "list[LinkedEvent]":
        """Blocking. The server's state read again; the pane's session's state as events."""
        ...

    def reset(self) -> None:
        """The link went down: what it said no longer holds."""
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


class LinkedActions(Protocol):
    """What muxtower does on a linked server (each call given a client made after the owner check)."""

    def approve(
        self, client: ServerPort, request_id: str, option: str | None, answers: list[list[str]] | None
    ) -> str | None:
        """Answers the request as the server lists it now; the option answered (None: answers). Conflict when it
        is gone."""
        ...

    def deny(self, client: ServerPort, request_id: str) -> None: ...
    def abort(self, client: ServerPort, session: str) -> None: ...
    def prompt(self, client: ServerPort, session: str, text: str, images: "list[ImageInput] | None") -> None: ...
