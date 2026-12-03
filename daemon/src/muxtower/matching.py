"""Matching a pattern someone wrote (an owner's runtime file, a trigger's condition) against text from outside. One that
backtracks exponentially would hold the interpreter for good under `re`: every thread of the daemon stops. So it runs on
the `regex` engine, which gives the interpreter up while it matches and stops at a time limit."""

import re
from collections.abc import Callable
from enum import Enum
from typing import Any, Literal, cast

import regex

LIMIT_S = 0.25  # one match; a sound pattern takes a few ms (the engine counts the process's CPU time)
DOTALL = regex.DOTALL
MULTILINE = regex.MULTILINE


class Unfinished(Enum):
    """The third answer of a search, next to a match and None: it ran out of time, so it says nothing about the text.
    False like None, for callers to whom no match and no answer are the same."""

    TIMED_OUT = "timed out"

    def __bool__(self) -> Literal[False]:
        return False


TIMED_OUT = Unfinished.TIMED_OUT
Found = re.Match[str] | None | Unfinished  # the engine's match has the methods of `re`'s


class BoundedPattern:
    def __init__(self, pattern: str, flags: int = 0) -> None:
        """ValueError when it does not compile (`regex.error` is none of its own)."""
        try:
            self.compiled = regex.compile(pattern, flags | regex.VERSION0)
        except regex.error as exc:
            raise ValueError(str(exc)) from exc

    def search(self, text: str) -> Found:
        return _bounded(self.compiled.search, text)

    def match(self, text: str) -> Found:
        return _bounded(self.compiled.match, text)


def _bounded(how: Callable[..., Any], text: str) -> Found:
    try:
        return cast(Found, how(text, timeout=LIMIT_S, concurrent=True))
    except TimeoutError:
        return TIMED_OUT
