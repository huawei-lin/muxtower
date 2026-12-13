"""OpenCode's HTTP API, over httpx: the only network code of a linked OpenCode. HTTP Basic auth to 127.0.0.1 only;
errors come out as muxtower's own, each with a fixed text, never the server's words or the request (which carry
nothing secret, but nothing is said that need not be). The `httpx` and `httpcore` loggers are pinned to WARNING
first, so no debug logging of a request (and its Authorization header) can ever be turned on through them.

The event stream is `/global/event` (Server-Sent Events): every event of the server, each wrapped as
`{"directory", "project", "payload": {"type", "properties"}}`; its `sync` copies are dropped. The server sends
`server.heartbeat` every 10 s, so a stream silent for `EVENT_TIMEOUT` (three missed) is taken for down."""

import json
import logging
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any

import httpx

from muxtower.errors import Conflict, NotFound, Unavailable
from muxtower.sources.opencode.ports import REQUEST_SECONDS, Event

EVENT_TIMEOUT = 30.0  # seconds without a byte on the stream: three missed heartbeats
UNREACHABLE = "the agent's server cannot be reached"
TIMED_OUT = "the agent's server did not answer in time"
SILENT = "the agent's server stopped sending events"
REFUSED_LOGIN = "the agent's server refused muxtower's credentials"
REFUSED = "the agent's server refused the request"
FAILED = "the agent's server failed"
GARBLED = "the agent's server answered something unreadable"
MISSING = "not found on the agent's server"
IGNORED = frozenset({"sync"})  # `/global/event`'s copies of events it also sends whole


def pin_loggers() -> None:
    """No request is ever logged by the HTTP libraries (their debug lines would carry the Authorization header)."""
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


def _check(status: int) -> None:
    if status in (401, 403):
        raise Unavailable(REFUSED_LOGIN)
    if status == 404:
        raise NotFound(MISSING)
    if 400 <= status < 500:
        raise Conflict(REFUSED)
    if status >= 300:
        raise Unavailable(FAILED)


def parse_sse(lines: Iterable[str]) -> Iterator[Event]:
    """Server-Sent Events lines → events: each block's `data:` lines joined, read as JSON, unwrapped from
    `/global/event`'s envelope. A block that is not an event (a comment, unreadable JSON, no type) is skipped."""
    data: list[str] = []
    for line in _ended(lines):
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif line == "" and data:
            raw, data = "\n".join(data), []
            if (event := _event(raw)) is not None:
                yield event


def _ended(lines: Iterable[str]) -> Iterator[str]:
    """The lines, then a blank one: a last block not yet ended is read too."""
    yield from lines
    yield ""


def _event(raw: str) -> Event | None:
    try:
        found = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(found, dict):
        return None
    directory = found.get("directory")
    payload = found.get("payload", found)
    if not isinstance(payload, dict) or not isinstance(kind := payload.get("type"), str) or kind in IGNORED:
        return None
    properties = payload.get("properties")
    return Event(
        kind, properties if isinstance(properties, dict) else {}, directory if isinstance(directory, str) else None
    )


class OpenCodeClient:
    def __init__(self, port: int, username: str, password: str, transport: httpx.BaseTransport | None = None) -> None:
        pin_loggers()
        self.port = port
        self._http = httpx.Client(
            base_url=f"http://127.0.0.1:{port}", auth=httpx.BasicAuth(username, password),
            timeout=REQUEST_SECONDS, transport=transport, trust_env=False, follow_redirects=False,
        )  # fmt: skip

    def __repr__(self) -> str:
        return f"OpenCodeClient(port={self.port})"

    def request(self, method: str, path: str, body: object | None = None, timeout: float = REQUEST_SECONDS) -> Any:
        try:
            response = self._http.request(method, path, json=body, timeout=timeout)
        except httpx.TimeoutException:
            raise Unavailable(TIMED_OUT) from None
        except httpx.HTTPError:
            raise Unavailable(UNREACHABLE) from None
        _check(response.status_code)
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            raise Unavailable(GARBLED) from None

    @contextmanager
    def events(self) -> Iterator[Iterator[Event]]:
        timeout = httpx.Timeout(REQUEST_SECONDS, read=EVENT_TIMEOUT)
        try:
            with self._http.stream("GET", "/global/event", timeout=timeout) as response:
                _check(response.status_code)
                yield parse_sse(response.iter_lines())
        except httpx.ReadTimeout:
            raise Unavailable(SILENT) from None
        except httpx.TimeoutException:
            raise Unavailable(TIMED_OUT) from None
        except httpx.HTTPError:
            raise Unavailable(UNREACHABLE) from None

    def close(self) -> None:
        self._http.close()
