"""The incidents of this daemon: counted by `tracker.py` (in memory, from the middleware), stored, audited and
told from this loop, never per failure: when one opens, steps or ends at once, otherwise at most every
WRITE_EVERY_SECONDS. A daemon with a hub tells its hub (the `security` link event, `told`), which tells the owner;
any other tells the owner itself (`notices.py`)."""

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from muxtower.infra.audit import AuditLog
from muxtower.security import text
from muxtower.security.models import (
    QUIET_SECONDS,
    SUMMARY_ADDRESSES,
    WRITE_EVERY_SECONDS,
    IncidentState,
    IncidentSummary,
    SecurityAction,
    SecurityIncident,
)
from muxtower.security.store import IncidentStore
from muxtower.security.tracker import Tracker, closes_at
from muxtower.security.windows import step_of

logger = logging.getLogger("muxtower")
ACTOR = "muxtower"
LOOK_SECONDS = 30.0  # how often it looks without being woken (an incident's quiet end, a throttled write)
PRUNE_SECONDS = 24 * 3600.0
TOLD_CLOSED_SECONDS = 24 * 3600  # an incident that ended is told to the hub this long after


class IncidentService:
    def __init__(
        self, store: IncidentStore, audit: AuditLog, tracker: Tracker | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:  # fmt: skip
        self.store = store
        self.audit = audit
        self.tracker = tracker or Tracker()
        self.clock = clock
        # Tells the owner of one of this daemon's incidents (`IncidentNotices.tell`); None while it has a hub,
        # which is told instead (`told`). Set by the app; read each time, as a node may join or leave a hub.
        self.tell_owner: Callable[[], Callable[[IncidentSummary], None] | None] = lambda: None
        self.version = 0  # bumped whenever `told` changes: a node's link sends it again
        self._told: list[IncidentSummary] = []
        self._wake: asyncio.Event | None = None
        self._written_at: datetime | None = None
        self._written_attempts = 0
        self._step = 0  # the step of the open incident last audited
        self._pruned_at: datetime | None = None

    # --- from the middleware (event loop) ----------------------------------------------------------------

    def wake(self) -> None:
        if self._wake is not None:
            self._wake.set()

    # --- the loop ------------------------------------------------------------------------------------------

    async def run_loop(self) -> None:
        self._wake = asyncio.Event()
        await asyncio.to_thread(self.start)
        while True:
            try:
                await asyncio.wait_for(self._wake.wait(), LOOK_SECONDS)
            except TimeoutError:
                pass
            self._wake.clear()
            try:
                await asyncio.to_thread(self.act)
            except Exception:  # a database error: counted on in memory, written at the next look
                logger.exception("security incidents: could not store or tell")

    def start(self) -> None:
        """Blocking. An incident left open by a stop: counted on when it is still within its quiet hour, else
        ended where it would have ended."""
        now = self.clock()
        stored = self.store.open_one()
        if stored is not None:
            if (now - stored.last_at).total_seconds() < QUIET_SECONDS:
                self.tracker.resume(stored)
                self._step = step_of(stored.attempts)
                self._written(stored, now)  # told again: the same Todo item, no push (its step was pushed)
            else:
                closed = stored.model_copy(
                    update={"state": IncidentState.CLOSED, "closed_at": closes_at(stored.last_at)}
                )
                self._ended(closed)
        self._prune(now)

    def act(self) -> None:
        """Blocking: whatever ended, opened, stepped, or waits to be written."""
        now = self.clock()
        for ended in self.tracker.tick(now):
            self._ended(ended)
        current = self.tracker.snapshot(now)
        if current is not None:
            if not current.incident_id:
                incident_id = self.store.write(current)
                self.tracker.stored(current.opened_at, incident_id)
                current = current.model_copy(update={"incident_id": incident_id})
                self.audit.record(ACTOR, SecurityAction.INCIDENT_OPEN.value, None, text.audit_detail(current, "open"))
                self._step = step_of(current.attempts)
                self._written(current, now)
            elif step_of(current.attempts) > self._step:
                self.store.write(current)
                self._step = step_of(current.attempts)
                self.audit.record(ACTOR, SecurityAction.INCIDENT_STEP.value, None, text.audit_detail(current, "step"))
                self._written(current, now)
            elif current.attempts != self._written_attempts and (
                self._written_at is None or (now - self._written_at).total_seconds() >= WRITE_EVERY_SECONDS
            ):
                self.store.write(current)
                self._written(current, now)
        self._prune(now)

    def flush(self) -> None:
        """Blocking: the open incident written as it is now (the daemon stops)."""
        current = self.tracker.snapshot(self.clock())
        if current is not None and current.incident_id:
            self.store.write(current)

    def _written(self, incident: SecurityIncident, now: datetime) -> None:
        self._written_at, self._written_attempts = now, incident.attempts
        self._tell(incident)

    def _ended(self, incident: SecurityIncident) -> None:
        incident_id = self.store.write(incident)
        incident = incident.model_copy(update={"incident_id": incident_id})
        self.audit.record(ACTOR, SecurityAction.INCIDENT_CLOSE.value, None, text.audit_detail(incident, "close"))
        self._step, self._written_attempts, self._written_at = 0, 0, None
        self._tell(incident)

    def _tell(self, incident: SecurityIncident) -> None:
        summary = IncidentSummary.model_validate(
            {**incident.model_dump(), "addresses": incident.addresses[:SUMMARY_ADDRESSES]}
        )
        now = self.clock()
        kept = [
            s for s in self._told
            if s.incident_id != summary.incident_id
            and s.closed_at is not None and (now - s.closed_at).total_seconds() < TOLD_CLOSED_SECONDS
        ]  # fmt: skip
        self._told = [summary, *kept[:1]]
        self.version += 1
        tell = self.tell_owner()
        if tell is not None:
            tell(summary)

    # --- reading (the history) -------------------------------------------------------------------------------

    def _live(self, incident: SecurityIncident) -> SecurityIncident:
        """The open incident as counted now, over what was last written."""
        current = self.tracker.snapshot(self.clock())
        return current if current is not None and current.incident_id == incident.incident_id else incident

    def page(self, before: int | None, limit: int) -> tuple[list[SecurityIncident], int | None]:
        """Blocking: newest first."""
        found, next_before = self.store.page(before, limit)
        return [self._live(i) for i in found], next_before

    def get(self, incident_id: int) -> SecurityIncident | None:
        """Blocking."""
        found = self.store.get(incident_id)
        return self._live(found) if found is not None else None

    def told(self) -> list[IncidentSummary]:
        """What a node tells its hub: its open incident and the one that ended last, within a day."""
        return list(self._told)

    def _prune(self, now: datetime) -> None:
        if self._pruned_at is not None and now - self._pruned_at < timedelta(seconds=PRUNE_SECONDS):
            return
        self._pruned_at = now
        if pruned := self.store.prune(now):
            logger.info("security incidents: %d older ones deleted", pruned)
