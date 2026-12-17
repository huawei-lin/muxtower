"""One pane observation: reuse a plugin's process lookup for its different answers, including misses."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from typing import TypeVar, cast

Reader = TypeVar("Reader")
Result = TypeVar("Result")
_reads: ContextVar[dict[tuple[object, object, int], object] | None] = ContextVar("pane_reads", default=None)


@contextmanager
def process_snapshot() -> Iterator[None]:
    """Only around synchronous pane queries, never across ticks, accounts, or other callers."""
    token = _reads.set({})
    try:
        yield
    finally:
        _reads.reset(token)


def once_per_pane(read: Callable[[Reader, int], Result]) -> Callable[[Reader, int], Result]:
    @wraps(read)
    def lookup(reader: Reader, pane_pid: int) -> Result:
        reads = _reads.get()
        if reads is None:
            return read(reader, pane_pid)
        key = (read, reader, pane_pid)
        if key not in reads:
            reads[key] = read(reader, pane_pid)
        return cast(Result, reads[key])

    return lookup
