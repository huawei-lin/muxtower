"""What a linked server's client does: the one seam between muxtower and the network (`client.py`), faked in tests."""

from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Any, Protocol

REQUEST_SECONDS = 5.0  # each request, a resync's included


@dataclass(frozen=True)
class Event:
    """One event of the server's stream: its type, its properties, and the folder (project) it is about."""

    type: str
    properties: dict[str, Any] = field(default_factory=dict)
    directory: str | None = None


class ServerPort(Protocol):
    def request(self, method: str, path: str, body: object | None = None, timeout: float = REQUEST_SECONDS) -> Any:
        """The answer's JSON (None for an empty one). Unavailable, Conflict or NotFound, each with a fixed text."""
        ...

    def events(self) -> AbstractContextManager[Iterator[Event]]:
        """The event stream, open while in the `with`: iterating it waits for the next event; a stream silent past
        its heartbeat timeout, closed, or refused raises Unavailable."""
        ...

    def close(self) -> None: ...
