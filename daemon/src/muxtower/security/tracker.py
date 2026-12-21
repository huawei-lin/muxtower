"""Failed credentials counted in memory, in bounded space, into at most one open incident (`docs/design.md` ›
Security incidents). Pure: no I/O, the time is given. `failed` runs on the event loop for every counted 401/403,
so it does constant work under one short lock; whatever is slow (the database, Todo, a push) is the service's,
from a snapshot."""

import hashlib
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime

from muxtower.security.models import (
    DISTINCT_CAP,
    KEPT_ADDRESSES,
    OPEN_AT,
    QUIET_SECONDS,
    WINDOW_SECONDS,
    AddressCount,
    AddressKind,
    FailureKind,
    IncidentState,
    KindCount,
    SecurityIncident,
)
from muxtower.security.windows import Ring, step_of

BUCKET_SECONDS = 10  # the 10-minute window, in 60 buckets: the peak
HOUR_BUCKET_SECONDS = 60  # the last hour, in 60 buckets


@dataclass(frozen=True)
class Address:
    """Where a failure came from, as counted: `key` is an IP address (IPv6 folded to its /64) or `invalid`."""

    key: str
    kind: AddressKind
    via_proxy: bool = False
    unforwarded: bool = False


@dataclass
class _Seen:
    address: Address
    attempts: int
    first_at: datetime
    last_at: datetime


def _short_hash(key: str) -> int:
    return int.from_bytes(hashlib.blake2b(key.encode(), digest_size=8).digest(), "big")


@dataclass
class Incident:
    """The open incident: exact counts for its first KEPT_ADDRESSES addresses, the rest summed."""

    opened_at: datetime
    last_at: datetime
    id: int = 0  # given once the service has stored it
    attempts: int = 0
    by_kind: dict[FailureKind, int] = field(default_factory=dict)
    addresses: dict[str, _Seen] = field(default_factory=dict)
    other_attempts: int = 0
    distinct: set[int] = field(default_factory=set)
    distinct_before: int = 0  # distinct addresses counted before a restart, beyond those kept
    capped: bool = False
    peak: int = 0
    peak_at: datetime | None = None
    window: Ring = field(default_factory=lambda: Ring(WINDOW_SECONDS // BUCKET_SECONDS, BUCKET_SECONDS))
    hour: Ring = field(default_factory=lambda: Ring(3600 // HOUR_BUCKET_SECONDS, HOUR_BUCKET_SECONDS))

    def add(self, kind: FailureKind, address: Address, at: datetime) -> None:
        self.attempts += 1
        self.last_at = max(self.last_at, at)
        self.by_kind[kind] = self.by_kind.get(kind, 0) + 1
        seen = self.addresses.get(address.key)
        if seen is not None:
            seen.attempts += 1
            seen.last_at = max(seen.last_at, at)
        elif len(self.addresses) < KEPT_ADDRESSES:
            self.addresses[address.key] = _Seen(address, 1, at, at)
        else:
            self.other_attempts += 1
        if seen is None and not self.capped:  # new to the kept ones, or past them: maybe a new address
            hashed = _short_hash(address.key)
            if hashed not in self.distinct:
                if len(self.distinct) < DISTINCT_CAP:
                    self.distinct.add(hashed)
                else:
                    self.capped = True
        stamp = at.timestamp()
        self.window.add(stamp)
        self.hour.add(stamp)
        in_window = self.window.sum(stamp)
        if in_window > self.peak:
            self.peak, self.peak_at = in_window, at

    def snapshot(self, now: datetime, state: IncidentState = IncidentState.OPEN) -> SecurityIncident:
        stamp = now.timestamp()
        seen = sorted(self.addresses.values(), key=lambda s: (-s.attempts, s.first_at))
        return SecurityIncident(
            incident_id=self.id, state=state, opened_at=self.opened_at, last_at=self.last_at,
            closed_at=closes_at(self.last_at) if state is IncidentState.CLOSED else None, attempts=self.attempts,
            attempts_last_hour=self.hour.sum(stamp) if state is IncidentState.OPEN else 0, peak_10min=self.peak,
            peak_at=self.peak_at or self.opened_at,
            addresses=[
                AddressCount(
                    address=s.address.key, kind=s.address.kind, via_proxy=s.address.via_proxy,
                    unforwarded=s.address.unforwarded, attempts=s.attempts, first_at=s.first_at, last_at=s.last_at,
                )
                for s in seen
            ],
            addresses_distinct=self.distinct_before + len(self.distinct), addresses_capped=self.capped,
            other_attempts=self.other_attempts,
            by_kind=[KindCount(kind=k, attempts=n) for k, n in sorted(self.by_kind.items())],
        )  # fmt: skip


def closes_at(last_at: datetime) -> datetime:
    return datetime.fromtimestamp(last_at.timestamp() + QUIET_SECONDS, UTC)


def resumed(stored: SecurityIncident) -> Incident:
    """An incident stored before a restart, counted on from where it was written. Its windows start empty and its
    distinct count goes on from the stored one (an address seen before and not kept may be counted again)."""
    incident = Incident(
        opened_at=stored.opened_at, last_at=stored.last_at, id=stored.incident_id, attempts=stored.attempts,
        by_kind={k.kind: k.attempts for k in stored.by_kind}, other_attempts=stored.other_attempts,
        capped=stored.addresses_capped, peak=stored.peak_10min, peak_at=stored.peak_at,
    )  # fmt: skip
    for a in stored.addresses[:KEPT_ADDRESSES]:
        address = Address(a.address, a.kind, a.via_proxy, a.unforwarded)
        incident.addresses[a.address] = _Seen(address, a.attempts, a.first_at, a.last_at)
        incident.distinct.add(_short_hash(a.address))
    incident.distinct_before = max(0, stored.addresses_distinct - len(incident.distinct))
    return incident


class Tracker:
    """At most one open incident per daemon. Thread-safe: `failed` on the event loop, the rest from the service's
    thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # The latest failures while none is open, at most OPEN_AT: the incident opens with them once OPEN_AT of
        # them fall within WINDOW_SECONDS.
        self._recent: deque[tuple[FailureKind, Address, datetime]] = deque(maxlen=OPEN_AT)
        self.incident: Incident | None = None
        self.ended: list[SecurityIncident] = []  # closed in memory, for the service to store
        self.version = 0  # bumped whenever an incident opens, steps, or ends: the service wakes
        self.counted = 0  # failures counted since the daemon started

    def failed(self, kind: FailureKind, address: Address, now: datetime) -> bool:
        """Counts one failure. True when the service should act now (an incident opened or reached a step)."""
        with self._lock:
            self.counted += 1
            self._close_if_quiet(now)
            incident = self.incident
            if incident is not None:
                before = step_of(incident.attempts)
                incident.add(kind, address, now)
                if step_of(incident.attempts) != before:
                    self.version += 1
                    return True
                return False
            self._recent.append((kind, address, now))
            first = self._recent[0][2]
            if len(self._recent) < OPEN_AT or (now - first).total_seconds() > WINDOW_SECONDS:
                return False
            incident = Incident(opened_at=first, last_at=first)
            for k, a, at in self._recent:
                incident.add(k, a, at)
            self._recent.clear()
            self.incident = incident
            self.version += 1
            return True

    def _close_if_quiet(self, now: datetime) -> None:
        incident = self.incident
        if incident is not None and (now - incident.last_at).total_seconds() >= QUIET_SECONDS:
            self.ended.append(incident.snapshot(now, IncidentState.CLOSED))
            self.incident = None
            self.version += 1

    def tick(self, now: datetime) -> list[SecurityIncident]:
        """Closes the open incident once it has been quiet long enough; what ended since the last tick."""
        with self._lock:
            self._close_if_quiet(now)
            ended, self.ended = self.ended, []
            return ended

    def snapshot(self, now: datetime) -> SecurityIncident | None:
        with self._lock:
            return self.incident.snapshot(now) if self.incident is not None else None

    def stored(self, opened_at: datetime, incident_id: int) -> None:
        """The service stored the incident that opened at `opened_at` under `incident_id`."""
        with self._lock:
            if self.incident is not None and self.incident.opened_at == opened_at and not self.incident.id:
                self.incident.id = incident_id

    def resume(self, stored: SecurityIncident) -> None:
        with self._lock:
            self.incident = resumed(stored)
