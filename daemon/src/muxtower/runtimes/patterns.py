"""The one way a runtime's patterns are matched against a screen. An owner writes their own (runtimes/*.toml), and one
that backtracks exponentially would hold the interpreter for good under `re`: every thread of the daemon stops. So
they run on the `regex` engine, which gives the interpreter up while it matches and stops at a time limit."""

import logging
import time
from collections.abc import Callable
from typing import Any

import regex

logger = logging.getLogger("muxtower.runtimes")

LIMIT_S = 0.25  # one match; a sound pattern takes a few ms (counted in the process's CPU time, by the engine)
REST_S = 60.0  # how long a pattern that ran out of time is left alone: it would on the next screen too

DOTALL = regex.DOTALL
MULTILINE = regex.MULTILINE


class ScreenPattern:
    """A compiled runtime pattern. A match that runs out of time is no match, and the pattern then rests."""

    def __init__(self, name: str, pattern: str, flags: int = 0) -> None:
        self.name = name  # what the log calls it: its runtime and where it stands in its file
        try:
            self.compiled = regex.compile(pattern, flags | regex.VERSION0)
        except regex.error as exc:  # no ValueError of its own, which a broken runtime file is expected to raise
            raise ValueError(f"{name}: {exc}") from exc
        self._rests_until = 0.0
        self._logged = False

    @property
    def resting(self) -> bool:
        """It ran out of time lately: that it does not match says nothing about the screen."""
        return time.monotonic() < self._rests_until

    def search(self, text: str) -> regex.Match[str] | None:
        return self._run(self.compiled.search, text)

    def match(self, text: str) -> regex.Match[str] | None:
        return self._run(self.compiled.match, text)

    def _run(self, how: Callable[..., Any], text: str) -> regex.Match[str] | None:
        if self.resting:
            return None
        try:
            return how(text, timeout=LIMIT_S, concurrent=True)
        except TimeoutError:
            self._rests_until = time.monotonic() + REST_S
            if not self._logged:
                self._logged = True
                logger.warning("runtime pattern %s takes too long on a screen: taken as no match", self.name)
            return None
