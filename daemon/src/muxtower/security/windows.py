"""What the tracker counts with: rings of buckets (constant memory at any rate), the key an address is counted
under, and the steps an incident is pushed at."""

import ipaddress

from muxtower.security.models import INVALID_ADDRESS, OPEN_AT, STEP_FACTOR


def address_key(address: str) -> str:
    """The key an address is counted under: the IP (an IPv4-mapped one as IPv4; IPv6 as its /64, which one host
    can rotate through), or `invalid`."""
    try:
        ip = ipaddress.ip_address(address.strip())
    except ValueError:
        return INVALID_ADDRESS
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.IPv6Network(f"{ip}/64", strict=False))
    return str(ip)


def step_of(attempts: int) -> int:
    """The highest push threshold reached: OPEN_AT, then each time ten times more (0 below OPEN_AT)."""
    step, nxt = 0, OPEN_AT
    while attempts >= nxt:
        step, nxt = nxt, nxt * STEP_FACTOR
    return step


class Ring:
    """Counts in fixed buckets over a sliding span, with a running total: constant memory and work at any rate."""

    def __init__(self, buckets: int, width: int) -> None:
        self.width = width
        self.counts = [0] * buckets
        self.head: int | None = None  # the bucket number (time // width) of the newest bucket
        self.total = 0

    def _advance(self, now: float) -> None:
        bucket = int(now // self.width)
        if self.head is None:
            self.head = bucket
            return
        if bucket <= self.head:  # the same bucket, or a clock that went back: counted in the newest
            return
        for i in range(1, min(bucket - self.head, len(self.counts)) + 1):
            index = (self.head + i) % len(self.counts)
            self.total -= self.counts[index]
            self.counts[index] = 0
        self.head = bucket

    def add(self, now: float, n: int = 1) -> None:
        self._advance(now)
        assert self.head is not None
        self.counts[self.head % len(self.counts)] += n
        self.total += n

    def sum(self, now: float) -> int:
        self._advance(now)
        return self.total
