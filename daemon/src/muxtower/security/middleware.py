"""Counts every 401/403 the daemon answers, and every WebSocket it closes with 4401/4403, as a failed credential
(`tracker.py`), unless the code that refused it marked it as no guess (`mark`). One place, failing closed: a 401 that
no code marked counts as `other`, and is logged once per route template, so a new way to refuse is never missed.

Outermost of the daemon's middleware (`serving.py` adds it last): it sees the final status, after the exception
handlers and the dependencies (a 401 from `require_device` included), and after LAN mode's Host check. It changes
nothing it sends: fail2ban sees what it saw before. Its own work per failure is constant, in memory, with no I/O."""

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from muxtower.security.models import FailureKind, Mark, NotAGuess
from muxtower.security.tracker import Address, Tracker

logger = logging.getLogger("muxtower")

SCOPE_KEY = "muxtower.auth_mark"  # a one-item list the middleware puts in the scope, for `mark` to fill
COUNTED_STATUSES = frozenset({401, 403})
COUNTED_CLOSES = frozenset({4401, 4403})


def mark(scope: Scope, value: Mark) -> None:
    """What the 401/403 (or 4401/4403) this request is about to get means: which credential was wrong, or why it
    is no guess. Without the middleware (a test app) it does nothing."""
    cell = scope.get(SCOPE_KEY)
    if isinstance(cell, list):
        cell[:] = [value]


class FailureCounter:
    def __init__(
        self, app: ASGIApp, tracker: Tracker, locate: Callable[[HTTPConnection], Address],
        wake: Callable[[], None], clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:  # fmt: skip
        self.app = app
        self.tracker = tracker
        self.locate = locate  # the client's address, as counted
        self.wake = wake  # an incident opened or stepped: the service acts now
        self.clock = clock
        self._told_other: set[str] = set()
        self._lock = threading.Lock()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        cell: list[Mark] = []
        scope[SCOPE_KEY] = cell
        counted = False

        async def sending(message: Message) -> None:
            nonlocal counted
            if not counted and self._refused(message):
                counted = True
                self._count(scope, cell[0] if cell else None)
            await send(message)

        await self.app(scope, receive, sending)

    @staticmethod
    def _refused(message: Message) -> bool:
        if message["type"] == "http.response.start":
            return message.get("status") in COUNTED_STATUSES
        if message["type"] == "websocket.close":
            return message.get("code") in COUNTED_CLOSES
        return False

    def _count(self, scope: Scope, found: Mark | None) -> None:
        if isinstance(found, NotAGuess):
            return
        if found is None:
            self._tell_other(scope)
        try:
            address = self.locate(HTTPConnection(scope))
        except Exception:  # never stop an answer for the count; logged
            logger.exception("security incidents: could not read a refused request's address")
            return
        if self.tracker.failed(found or FailureKind.OTHER, address, self.clock()):
            self.wake()

    def _tell_other(self, scope: Scope) -> None:
        route: Any = scope.get("route")
        template = getattr(route, "path", None) or "(no route)"  # the template, never the path asked for
        with self._lock:
            if template in self._told_other:
                return
            self._told_other.add(template)
        logger.warning(
            "an unclassified 401/403 on %s: counted as a failed credential (security/middleware.py)", template
        )
