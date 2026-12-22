"""Pairing by request: a device that is not paired asks (a public route) and shows a QR; a paired device that scans
it (or types its short code) allows it, and the waiting device receives one-time pairing codes for every daemon
the allowing device has (`POST /v1/pair/claim` at each: every token is minted by its own daemon on claim).

A request is inert: nothing is pushed or listed, so only someone holding its QR and a device token learns of it.
Two keys: the QR's `approve_secret` (with a device token) sees and decides it; the `waiter_key`, which never leaves
the waiting device, alone reads the answer. Kept in memory only, secrets as sha256: a restart forgets every request
and its codes (they expire unused). Limits: creates per address, pending per address, pending in all (some kept
for requests not from the internet), polls per client, finds per device."""

import hashlib
import logging
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from muxtower.auth.limits import Windows
from muxtower.auth.pairing import new_code, normalize
from muxtower.auth.request_models import (
    PairRequestCreated,
    PairRequestFind,
    PairRequestState,
    PairRequestStatus,
    PairRequestView,
    PairTarget,
)
from muxtower.auth.request_source import CAUTIONS, SourceKind
from muxtower.errors import Conflict, Invalid, NotFound, TooManyRequests, Unauthorized
from muxtower.security.models import FailureKind
from muxtower.security.windows import address_key

logger = logging.getLogger("muxtower")

PENDING_SECONDS = 300  # a request waits this long for a decision
UNREAD_SECONDS = 300  # an allowed answer nobody read is dropped this long after Allow
HOLD_SECONDS = 120  # once read, it is given again (a lost response) this long, never past UNREAD_SECONDS
CREATES_PER_ADDRESS = 5
CREATE_WINDOW_SECONDS = 600
PENDING_PER_ADDRESS = 2
PENDING_IN_ALL = 10
PENDING_FROM_INTERNET = 7  # the rest are kept for this machine, a private network, a tailnet
POLLS_PER_MINUTE = 120  # per client: well above one poll every 2 s, room for several behind one NAT
FINDS_PER_MINUTE = 10  # per device: a stolen token cannot walk the short codes
WARN_EVERY_SECONDS = 600
NOT_ENABLED = "pairing requests are turned off here ([pairing] requests): pair with a code (muxtower pair)"
NO_APPROVER = "no device is paired here to allow a request: pair the first one with `muxtower pair`"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _same(stored: str, presented: str) -> bool:
    return secrets.compare_digest(stored, _hash(presented))


@dataclass
class _Request:
    id: str
    approve_hash: str
    waiter_hash: str
    short_hash: str
    match_code: str
    device_name: str
    source: str
    kind: SourceKind
    created_at: datetime
    state: PairRequestState = PairRequestState.PENDING
    decided_at: datetime | None = None
    read_at: datetime | None = None
    targets: list[PairTarget] | None = None

    def ends(self) -> datetime:
        if self.state is PairRequestState.ALLOWED and self.decided_at is not None:
            unread = self.decided_at + timedelta(seconds=UNREAD_SECONDS)
            return unread if self.read_at is None else min(unread, self.read_at + timedelta(seconds=HOLD_SECONDS))
        return self.created_at + timedelta(seconds=PENDING_SECONDS)


class PairRequests:
    def __init__(
        self,
        enabled: bool,
        can_approve: Callable[[], bool],
        make_code: Callable[[str], str],
        daemon_name: str,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.enabled = enabled
        self.can_approve = can_approve  # a device is paired here that could allow it
        self.make_code = make_code  # (the allowing device's name): a one-time pairing code here, made by it
        self.daemon_name = daemon_name
        self.clock = clock
        self._lock = threading.Lock()
        self._requests: dict[str, _Request] = {}
        self._creates = Windows(CREATE_WINDOW_SECONDS, CREATES_PER_ADDRESS)
        self._polls = Windows(60, POLLS_PER_MINUTE)
        self._finds = Windows(60, FINDS_PER_MINUTE)
        self._warned: dict[str, datetime] = {}

    def warn(self, key: str, message: str, *args: object) -> None:
        """One warning per `key` every WARN_EVERY_SECONDS: the public route can be called in a loop."""
        now = self.clock()
        with self._lock:
            last = self._warned.get(key)
            if last is not None and (now - last).total_seconds() < WARN_EVERY_SECONDS:
                return
            self._warned[key] = now
        logger.warning(message, *args)

    def _sweep(self, now: datetime) -> None:
        for gone in [r.id for r in self._requests.values() if r.ends() <= now]:
            del self._requests[gone]  # its codes with it: nothing holds them after this

    def _pending(self) -> list[_Request]:
        return [r for r in self._requests.values() if r.state is PairRequestState.PENDING]

    def create(self, device_name: str, source: str, kind: SourceKind) -> PairRequestCreated:
        if not self.enabled:
            raise Conflict(NOT_ENABLED)
        if not self.can_approve():
            raise Conflict(NO_APPROVER)
        now = self.clock()
        key = address_key(source)  # what is limited; the request keeps the address itself, shown to who allows it
        with self._lock:
            self._sweep(now)
            self._creates.take(key, now.timestamp(), "pairing requests from this address")
            pending = self._pending()
            capped = len(pending) >= PENDING_IN_ALL or (
                kind is SourceKind.INTERNET and sum(r.kind is kind for r in pending) >= PENDING_FROM_INTERNET
            )
            full = capped or sum(address_key(r.source) == key for r in pending) >= PENDING_PER_ADDRESS
            made = None if full else self._add(device_name, source, kind, now)
        if made is None:  # checked and added under one lock: two at once never pass a cap together
            if capped:  # every slot taken (a flood, likely): said once in a while, never per request
                self.warn(
                    "capped", "pairing requests are at their cap (%s waiting): new ones are refused", len(pending)
                )
            raise TooManyRequests("too many pairing requests wait; try again in a few minutes", retry_after=60)
        return made

    def _add(self, device_name: str, source: str, kind: SourceKind, now: datetime) -> PairRequestCreated:
        """Under the lock."""
        shorts = {r.short_hash for r in self._requests.values()}
        short = new_code()
        while _hash(normalize(short)) in shorts:
            short = new_code()
        made = PairRequestCreated(
            id=secrets.token_urlsafe(16),
            approve_secret=secrets.token_urlsafe(32),
            waiter_key=secrets.token_urlsafe(32),
            short_code=short,
            match_code=f"{secrets.randbelow(10_000):04d}",
            expires_at=now + timedelta(seconds=PENDING_SECONDS),
        )
        self._requests[made.id] = _Request(
            id=made.id, approve_hash=_hash(made.approve_secret), waiter_hash=_hash(made.waiter_key),
            short_hash=_hash(normalize(short)), match_code=made.match_code, device_name=device_name,
            source=source, kind=kind, created_at=now,
        )  # fmt: skip
        return made

    def status(self, request_id: str, waiter_key: str, client: str) -> PairRequestStatus:
        """The waiting device's poll. 404: gone (expired, read out, a restart); 401: the key is wrong."""
        now = self.clock()
        with self._lock:
            self._sweep(now)
            self._polls.take(address_key(client), now.timestamp(), "polls")
            found = self._requests.get(request_id)
            if found is None:
                raise NotFound("no such pairing request (it expired): make a new one")
            if not _same(found.waiter_hash, waiter_key):
                raise Unauthorized("wrong key for this pairing request", FailureKind.WAITER_KEY)
            if found.state is PairRequestState.ALLOWED and found.read_at is None:
                found.read_at = now
            answer = PairRequestStatus(
                state=found.state, expires_at=found.ends(), match_code=found.match_code,
                device_name=found.device_name, targets=list(found.targets or []) or None,
            )  # fmt: skip
            if found.state is PairRequestState.DENIED:
                del self._requests[found.id]  # told once
        return answer

    def find(self, body: PairRequestFind, device: str) -> PairRequestView:
        now = self.clock()
        with self._lock:
            self._sweep(now)
            self._finds.take(device, now.timestamp(), "lookups from this device")
            if body.short_code is not None:
                wanted = _hash(normalize(body.short_code))
                found = next((r for r in self._pending() if secrets.compare_digest(r.short_hash, wanted)), None)
            else:
                found = self._requests.get(body.id or "")
                if found is not None and not _same(found.approve_hash, body.approve_secret or ""):
                    found = None
            if found is None or found.state is not PairRequestState.PENDING:
                raise NotFound("no pairing request waits with that code here")
            return self._view(found)

    def _view(self, found: _Request) -> PairRequestView:
        return PairRequestView(
            id=found.id, device_name=found.device_name, match_code=found.match_code, source=found.source,
            source_kind=found.kind, caution=CAUTIONS.get(found.kind), state=found.state,
            created_at=found.created_at, expires_at=found.ends(),
        )  # fmt: skip

    def _decidable(self, request_id: str, now: datetime) -> _Request:
        self._sweep(now)
        found = self._requests.get(request_id)
        if found is None:
            raise NotFound("no such pairing request (it expired)")
        if found.state is not PairRequestState.PENDING:
            raise Conflict(f"this pairing request was {found.state.value} already")
        return found

    def allow(self, request_id: str, device: str, name: str | None, targets: list[PairTarget]) -> PairRequestView:
        """`targets`: the allowing device's codes for its other daemons; this daemon's own is added first."""
        if any(t.url is None for t in targets):
            raise Invalid("each target names its daemon's url (this daemon's own code is added here)")
        with self._lock:
            self._decidable(request_id, self.clock())
        own = PairTarget(url=None, name=self.daemon_name, code=self.make_code(device))  # never under the lock
        now = self.clock()
        with self._lock:
            found = self._decidable(request_id, now)
            found.state, found.decided_at = PairRequestState.ALLOWED, now
            found.targets = [own, *targets]
            if name is not None:
                found.device_name = name
            return self._view(found)

    def deny(self, request_id: str) -> PairRequestView:
        now = self.clock()
        with self._lock:
            found = self._decidable(request_id, now)
            found.state, found.decided_at = PairRequestState.DENIED, now
            return self._view(found)
