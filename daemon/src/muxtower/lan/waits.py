"""How long the router of an approved network has gone unconfirmed, and when to ask for it again.

An address is served without its router's MAC address once that was asked for WAIT_SECONDS, counted from when this
address was first seen behind this router. The count starts again when either changes, and after a check that came
far too late: the machine slept, and may have woken up elsewhere."""

import time
from collections.abc import Iterable
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network

from muxtower.lan.plan import Place

WAIT_SECONDS = 10.0
LATE_SECONDS = 30.0
ASKS = 5  # in a row
ASK_AGAIN_SECONDS = 60.0

Behind = tuple[IPv4Network, IPv4Address | None]


def awake_or_not() -> float:
    """Seconds that go on while the machine sleeps, which `time.monotonic` does not count on macOS or Linux."""
    return time.clock_gettime(getattr(time, "CLOCK_BOOTTIME", time.CLOCK_MONOTONIC))


def behind(place: Place) -> Behind:
    return place.network.subnet, place.network.gateway


@dataclass
class _Wait:
    behind: Behind
    since: float
    asks: int = 0
    asked_at: float = 0.0
    refuted: bool = False  # another router's MAC address was read here: not served on trust any more

    def still(self, now: Behind | None) -> bool:
        """The address is where it was. A refuted router whose route is hidden (a VPN) is no other router."""
        return now == self.behind or (self.refuted and now == (self.behind[0], None))


class RouterWaits:
    def __init__(self) -> None:
        self._waits: dict[str, _Wait] = {}
        self._checked: float | None = None

    def clear(self) -> None:
        self._waits.clear()

    def forgive(self) -> None:
        """The approvals changed: what was refuted may be approved now."""
        self._waits = {address: wait for address, wait in self._waits.items() if not wait.refuted}

    def late(self, now: float) -> bool:
        """This check came far too late after the last one."""
        last, self._checked = self._checked, now
        if last is None or now - last <= LATE_SECONDS:
            return False
        self.clear()
        return True

    def over(self, here: Iterable[Place], now: float) -> set[str]:
        """The addresses that waited long enough. Forgets those gone, or behind another router."""
        places = {place.address: behind(place) for place in here}
        self._waits = {address: w for address, w in self._waits.items() if w.still(places.get(address))}
        return {a for a, w in self._waits.items() if not w.refuted and now - w.since >= WAIT_SECONDS}

    def refute(self, place: Place, now: float) -> None:
        self._waits[place.address] = _Wait(behind(place), now, refuted=True)

    def answered(self, address: str) -> bool:
        """The router is confirmed: whether it had been waited for."""
        return self._waits.pop(address, None) is not None

    def due(self, place: Place, now: float) -> bool:
        """Starts the wait, if there is none. Whether to ask for the router now."""
        wait = self._waits.setdefault(place.address, _Wait(behind(place), now))
        if place.network.gateway is None or (wait.asks >= ASKS and now - wait.asked_at < ASK_AGAIN_SECONDS):
            return False
        wait.asks, wait.asked_at = wait.asks + 1, now
        return True

    def waiting(self, now: float) -> bool:
        """An address is not served yet for want of its router: look again soon."""
        return any(not w.refuted and now - w.since < WAIT_SECONDS for w in self._waits.values())
