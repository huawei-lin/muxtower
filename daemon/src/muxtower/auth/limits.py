"""Attempts counted per key in a sliding window (pairing requests: per address, per client, per device)."""

from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime

from muxtower.errors import TooManyRequests


@dataclass
class Windows:
    """Sliding windows of attempts per key, pruned as they are read."""

    seconds: float
    limit: int
    seen: dict[str, deque[datetime]] = field(default_factory=lambda: defaultdict(deque))

    def take(self, key: str, now: datetime, what: str) -> None:
        window = self.seen[key]
        while window and (now - window[0]).total_seconds() > self.seconds:
            window.popleft()
        if len(window) >= self.limit:
            wait = int(self.seconds - (now - window[0]).total_seconds()) + 1
            raise TooManyRequests(f"too many {what}; try again in {wait} s", retry_after=wait)
        window.append(now)
        for stale in [k for k, w in self.seen.items() if not w]:
            del self.seen[stale]
