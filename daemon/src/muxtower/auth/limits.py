"""Attempts counted per key in a sliding window (pairing codes and pairing requests: per address, per client, per
device), in bounded memory: a key whose attempts have all left the window is forgotten, and past `cap` keys the one
quiet longest goes. An address is keyed by `security.windows.address_key`: one host can rotate through its IPv6 /64."""

import threading
from collections import OrderedDict, deque

from muxtower.errors import TooManyRequests

KEYS_CAP = 4096


class Windows:
    """Sliding windows of attempts per key. Thread-safe. `now` is in seconds, on a clock of the caller's choice."""

    def __init__(self, seconds: float, limit: int, cap: int = KEYS_CAP) -> None:
        self.seconds = seconds
        self.limit = limit
        self.cap = cap
        self.seen: OrderedDict[str, deque[float]] = OrderedDict()  # the key with the oldest last attempt first
        self._lock = threading.Lock()

    def _left(self, at: float, now: float) -> bool:
        return now - at > self.seconds

    def _open(self, key: str, now: float, what: str) -> deque[float]:
        """The key's attempts still in the window; TooManyRequests when it is full. Under the lock."""
        while self.seen and self._left(next(iter(self.seen.values()))[-1], now):
            self.seen.popitem(last=False)
        window = self.seen.get(key) or deque()
        while window and self._left(window[0], now):
            window.popleft()
        if not window:  # none is kept empty: its last attempt is read above (they can come out of order)
            self.seen.pop(key, None)
        if len(window) >= self.limit:
            wait = int(self.seconds - (now - window[0])) + 1
            raise TooManyRequests(f"too many {what}; try again in {wait} s", retry_after=wait)
        return window

    def check(self, key: str, now: float, what: str) -> None:
        """As `take`, but counts nothing."""
        with self._lock:
            self._open(key, now, what)

    def take(self, key: str, now: float, what: str) -> None:
        with self._lock:
            window = self._open(key, now, what)
            window.append(now)
            self.seen[key] = window
            self.seen.move_to_end(key)
            if len(self.seen) > self.cap:
                self.seen.popitem(last=False)
