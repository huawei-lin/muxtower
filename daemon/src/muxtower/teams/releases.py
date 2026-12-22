"""When a session whose last turn failed gets a held task all the same (`teams/tasks.py`), or the
events it watches for (`sessions/watches.py`): one message, to find out whether it works again; the rest stay behind it.
By time where the error passes by itself (when its limit resets, else after a while, longer each time), never by time
where a person has to act: there, once its sign-in changed. Always once the owner presses Try again.

Kept by the hub, a row a session. A failure is known by when it happened (`TurnError.since`), as its machine says; one
that does not say (an older node's) is never let through."""

import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from muxtower.runtimes.errors import OWNERS, ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import Session
from muxtower.teams.ports import Release, TaskRepository

AFTER_RESET = timedelta(minutes=1)
WAITS = tuple(timedelta(minutes=m) for m in (5, 10, 20, 40, 60))  # the last one again and again
# A task just let through takes this long to show as a turn (or as a new failure, which ends the wait).
TAKING = timedelta(seconds=30)


def due_at(session: Session, step: int, start: datetime) -> datetime | None:
    pending = session.pending
    if pending is None or pending.error is None or pending.error.kind in OWNERS:
        return None
    if pending.error.kind == ErrorKind.USAGE_LIMIT and pending.resets_at is not None and pending.resets_at > start:
        return pending.resets_at + AFTER_RESET
    return start + WAITS[min(step, len(WAITS) - 1)]


def _signed_in(session: Session) -> datetime | None:
    return session.pending.error.signed_in_at if session.pending and session.pending.error else None


class Releases:
    """A tap, a time and a sign-in that come together let one task through: `released` settles all, under the lock."""

    def __init__(self, repo: TaskRepository) -> None:
        self.repo = repo
        self.now: Callable[[], datetime] = lambda: datetime.now(UTC)
        self._lock = threading.Lock()
        self._rows = repo.releases()
        self._taken: set[str] = set()  # sessions a message is on its way to now, by one of those who send

    def _keep(self, session_id: str, row: Release | None) -> None:
        if self._rows.get(session_id) == row:
            return
        self.repo.save_release(session_id, row)
        if row is None:
            del self._rows[session_id]
        else:
            self._rows[session_id] = row

    def _row(self, session: Session) -> Release | None:
        """Under the lock. Its failure's row, a new one for a new failure; None when it is in none that is known."""
        error = session.pending.error if session.pending else None
        if session.state != AgentState.ERROR or error is None:
            return None
        known = self._rows.get(session.id)
        if known is None or known.since != error.since:
            step = known.step if known else 0
            known = Release(error.since, step, due_at(session, step, error.since), False)
            self._keep(session.id, known)
        return known

    def look(self, find: Callable[[str], Session | None]) -> None:
        """Those out of their error: at work, what was let through may still fail, so its waits go on; else over."""
        with self._lock:
            known = list(self._rows)
        for session_id in known:
            session = find(session_id)
            if session is None or session.offline or session.state in (AgentState.ERROR, AgentState.UNKNOWN):
                continue  # not known now
            with self._lock:
                if (row := self._rows.get(session_id)) is not None:
                    self._keep(session_id, replace(row, asked=False) if session.state == AgentState.BUSY else None)

    def due(self, session: Session) -> bool:
        with self._lock:
            return self._due(session)

    def _due(self, session: Session) -> bool:
        row = self._row(session)
        if row is None or session.id in self._taken:
            return False
        signed_in = _signed_in(session)
        taking = row.released_at is not None and self.now() - row.released_at < TAKING
        return (
            (row.asked and not taking)
            or (row.due_at is not None and self.now() >= row.due_at)
            or (signed_in is not None and signed_in != row.signed_in_at)
        )

    def through(self, session: Session, send: Callable[[], bool]) -> bool:
        """`send`s the one message that is due to it, if one is: whether it went. One sender at a time."""
        with self._lock:
            if not self._due(session):
                return False
            self._taken.add(session.id)
        went = False
        try:
            went = send()
        finally:
            if went:
                self.released(session)
            with self._lock:
                self._taken.discard(session.id)
        return went

    def released(self, session: Session) -> None:
        with self._lock:
            if (row := self._row(session)) is not None:
                now, step = self.now(), row.step + 1
                self._keep(
                    session.id, Release(row.since, step, due_at(session, step, now), False, now, _signed_in(session))
                )

    def ask(self, session: Session) -> bool:
        """Try again: one task is due, however often it is pressed. Right after one went, whose turn does not show yet,
        it meant that one: the next is due only if nothing came of it. False when it is in no error known here."""
        with self._lock:
            row = self._row(session)
            if row is not None:
                self._keep(session.id, replace(row, asked=True))
            return row is not None
