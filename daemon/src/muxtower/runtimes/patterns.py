"""The one way a runtime's patterns are matched against a screen: bounded (`matching.py`), and one that ran out of time
rests, since every pane is read every second."""

import logging
import time
from collections.abc import Callable

from muxtower.matching import DOTALL, MULTILINE, TIMED_OUT, BoundedPattern, Found

__all__ = ["DOTALL", "MULTILINE", "ScreenPattern"]
logger = logging.getLogger("muxtower.runtimes")

FIRST_REST_S = 1.0  # after a first timeout, which may only be a busy machine's: a prompt must not stay unseen
LONGEST_REST_S = 60.0  # doubled up to this while it keeps running out of time


class ScreenPattern:
    """A compiled runtime pattern; a search it does not finish, or rests from, is TIMED_OUT."""

    def __init__(self, name: str, pattern: str, flags: int = 0) -> None:
        self.name = name  # what the log calls it: its runtime and where it stands in its file
        try:
            self.bounded = BoundedPattern(pattern, flags)
        except ValueError as exc:
            raise ValueError(f"{name}: {exc}") from exc
        self._rests_until = 0.0
        self._rest = FIRST_REST_S
        self._logged = False

    def search(self, text: str) -> Found:
        return self._run(self.bounded.search, text)

    def match(self, text: str) -> Found:
        return self._run(self.bounded.match, text)

    def _run(self, how: Callable[[str], Found], text: str) -> Found:
        if time.monotonic() < self._rests_until:
            return TIMED_OUT
        found = how(text)
        if found is not TIMED_OUT:
            self._rest = FIRST_REST_S
            return found
        self._rests_until = time.monotonic() + self._rest
        self._rest = min(self._rest * 2, LONGEST_REST_S)
        if not self._logged:
            self._logged = True
            logger.warning("runtime pattern %s takes too long on a screen: taken as no match", self.name)
        return TIMED_OUT
