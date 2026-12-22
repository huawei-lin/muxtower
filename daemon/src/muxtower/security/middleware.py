"""Counts every 401/403 the daemon answers, and every WebSocket it closes with 4401/4403, as a failed credential
(`tracker.py`), unless the code that refused it marked it as no guess (`mark`). One place, failing closed: a 401 that
no code marked counts as `other`, and is logged once per route template, so a new way to refuse is never missed.

Outermost of the daemon's middleware (`serving.py` adds it last): it sees the final status, after the exception
handlers and the dependencies (a 401 from `require_device` included), and after LAN mode's Host check. It changes
one thing it sends: at an address with too many wrong tokens (`auth/failed.py`) a failed one, still counted, gets the
same 429 whatever it was. Until then fail2ban sees every 401/403. Its own work per failure is constant, in memory,
with no I/O."""

import json
import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from muxtower.auth.failed import ENDED_KEY, HELD_KEY, PLACE_KEY, FailedTokens
from muxtower.security.models import FailureKind, Mark, NotAGuess
from muxtower.security.tracker import Address, Tracker

logger = logging.getLogger("muxtower")

SCOPE_KEY = "muxtower.auth_mark"  # a one-item list the middleware puts in the scope, for `mark` to fill
COUNTED_STATUSES = frozenset({401, 403})
COUNTED_CLOSES = frozenset({4401, 4403})
# What the limiter on failed tokens answers for. Pairing codes and keys have their own (`auth/limits.py`).
TOKENS = frozenset({FailureKind.DEVICE_TOKEN, FailureKind.SESSION_TOKEN, FailureKind.NODE_TOKEN})
REPLACED_HEADERS = frozenset({b"content-type", b"content-length", b"retry-after", b"x-muxtower-auth"})


def mark(scope: Scope, value: Mark) -> None:
    """What the 401/403 (or 4401/4403) this request is about to get means: which credential was wrong, or why it
    is no guess. Without the middleware (a test app) it does nothing."""
    cell = scope.get(SCOPE_KEY)
    if isinstance(cell, list):
        cell[:] = [value]


class FailureCounter:
    def __init__(
        self, app: ASGIApp, tracker: Tracker, locate: Callable[[HTTPConnection], Address],
        wake: Callable[[], None], failed: FailedTokens, look: Callable[[HTTPConnection], None],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:  # fmt: skip
        self.app = app
        self.tracker = tracker
        self.locate = locate  # the client's address, as counted
        self.wake = wake  # an incident opened or stepped: the service acts now
        self.failed = failed
        self.look = look  # at every request: a proxy nobody trusts is told of before it matters
        self.clock = clock
        self._told_other: set[str] = set()
        self._lock = threading.Lock()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        cell: list[Mark] = []
        scope[SCOPE_KEY] = cell
        scope[HELD_KEY], scope[PLACE_KEY], scope[ENDED_KEY] = [], [], []
        self.look(HTTPConnection(scope))
        counted = accepted = replaced = False

        async def sending(message: Message) -> None:
            nonlocal counted, accepted, replaced
            if replaced:  # the rest of the answer the 429 took the place of
                return
            if not counted and self._refused(message):
                counted = True
                found = cell[0] if cell else None
                self._count(scope, found)
                wait = self._wait(scope, found)
                if wait is not None and not accepted:  # an accepted socket can only be closed
                    replaced = await self._too_many(scope, message, wait, send)
                    if replaced:
                        return
            accepted = accepted or message["type"] == "websocket.accept"
            await send(message)

        try:
            await self.app(scope, receive, sending)
        finally:
            self.failed.ended(HTTPConnection(scope))

    def _wait(self, scope: Scope, found: Mark | None) -> int | None:
        """The seconds to wait when this failure is answered 429 (a stale credential of our own too, or the answer
        would tell it from a wrong one); a wrong token is counted against its address."""
        if found not in TOKENS and found is not NotAGuess.STALE_OURS:
            return None
        return self.failed.failed(HTTPConnection(scope), wrong=found in TOKENS)

    @staticmethod
    async def _too_many(scope: Scope, refusal: Message, wait: int, send: Send) -> bool:
        """The 429 in place of `refusal`, with the headers its middlewares gave it (CORS). False: a socket on a server
        that can only close it."""
        kind = "http.response"
        if scope["type"] == "websocket":
            kind = "websocket.http.response"
            if kind not in scope.get("extensions", {}):
                return False
        body = json.dumps({"detail": f"too many wrong tokens from this address; try again in {wait} s"}).encode()
        kept = [(k, v) for k, v in refusal.get("headers", []) if k.lower() not in REPLACED_HEADERS]
        own = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
               (b"retry-after", str(wait).encode())]  # fmt: skip
        await send({"type": f"{kind}.start", "status": 429, "headers": [*own, *kept]})
        await send({"type": f"{kind}.body", "body": body})
        return True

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
