"""How long the audit log is kept (`[audit]`): the security history, exactly what `events.py` serves, by limits of its
own, so that no flood of other rows pushes it out. A rows limit takes no row younger than a floor, so a flood of its own
kind (a stolen token asking for pairing codes) pushes out nothing recent either: the log is over its limit instead, and
says so. Two rows are never deleted: the newest `paired` (what tells a daemon started without its pairing latch that a
device was paired before, `auth/latch.py`), and the newest of all (SQLite would give its id again, and the history is
paged by id)."""

import asyncio
import json
import logging
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta

from muxtower.config import AuditSettings
from muxtower.infra.db import Database
from muxtower.security.events import SECURITY_ROW, SECURITY_ROW_ARGS
from muxtower.security.models import KEPT_DAYS, SecurityAction

logger = logging.getLogger("muxtower.audit")

FLOOR_DAYS = 8  # what a rows limit never takes: a team's activity reads the last 7
SECURITY_FLOOR_DAYS = KEPT_DAYS  # as long as an incident is kept once it ended
LONG_SILENCE = timedelta(days=30)  # the log's newest row older than this at the start: is the clock right?
SILENCE_WAIT_SECONDS = 86_400.0  # then nothing is deleted until the daemon has run this long
FIRST_SECONDS = 120.0  # after the start, which has enough to do
EVERY_SECONDS = 3600.0
BATCH = 500  # rows deleted in one transaction: the daemon's one connection is held that long
PAUSE_SECONDS = 0.05  # between two, for who waits for it
AT_ONCE = 50_000  # rows found in one round: the next takes the rest

_DUE = f"""
WITH kept AS (
    SELECT id, at, {SECURITY_ROW} AS security FROM audit_log
), ranked AS (
    SELECT id, at, security, ROW_NUMBER() OVER (PARTITION BY security ORDER BY id DESC) AS nth FROM kept
)
SELECT id FROM ranked
WHERE CASE WHEN security THEN at < ? OR (nth > ? AND at < ?) ELSE at < ? OR (nth > ? AND at < ?) END
    AND id <> COALESCE((SELECT MAX(id) FROM audit_log WHERE action = ?), 0)
    AND id <> (SELECT MAX(id) FROM audit_log)
ORDER BY id LIMIT ?
"""  # noqa: S608 - constants
_YOUNG = f"SELECT COUNT(*) FROM audit_log WHERE at >= ? AND {SECURITY_ROW} = ?"  # noqa: S608 - constants
_DELETE = """
DELETE FROM audit_log WHERE id IN (SELECT value FROM json_each(?)) AND id <> (SELECT MAX(id) FROM audit_log)
"""


class AuditRetention:
    """Made at the daemon's start, before it writes to the log: it reads how long the log was silent."""

    def __init__(
        self,
        db: Database,
        limits: Callable[[], AuditSettings],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        uptime: Callable[[], float] = time.monotonic,
    ) -> None:
        self.db = db
        self.limits = limits
        self.clock = clock
        self.uptime = uptime
        self._from: float | None = None  # nothing is deleted before this (`uptime`)
        with db.connect() as conn:
            newest = conn.execute("SELECT at FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
        if newest is not None and clock() - datetime.fromisoformat(newest["at"]) > LONG_SILENCE:
            self._from = uptime() + SILENCE_WAIT_SECONDS
            logger.warning(
                "audit log: its newest row is of %s, over %d days ago: nothing is deleted from it for a day, in case "
                "the clock is wrong",
                newest["at"], LONG_SILENCE.days,
            )  # fmt: skip

    def due(self) -> list[int]:
        """The rows past their limits, oldest first. Read on a connection of its own: a scan of the whole log, which
        would hold everything else that waits for the shared one."""
        limits, now = self.limits(), self.clock()

        def before(days: int) -> str:
            return (now - timedelta(days=days)).isoformat()

        security_floor, floor = before(SECURITY_FLOOR_DAYS), before(FLOOR_DAYS)
        args = (
            *SECURITY_ROW_ARGS,
            before(limits.security_keep_days), limits.security_keep_rows, security_floor,
            before(limits.keep_days), limits.keep_rows, floor,
            SecurityAction.PAIRED.value, AT_ONCE,
        )  # fmt: skip
        with closing(sqlite3.connect(self.db.path, timeout=5)) as conn:
            conn.execute("PRAGMA query_only = ON")
            ids = [row[0] for row in conn.execute(_DUE, args)]
            security = conn.execute(_YOUNG, (security_floor, *SECURITY_ROW_ARGS, 1)).fetchone()[0]
            other = conn.execute(_YOUNG, (floor, *SECURITY_ROW_ARGS, 0)).fetchone()[0]
        if security > limits.security_keep_rows or other > limits.keep_rows:
            logger.warning(
                "audit log: over its rows limit, as what is recent is kept: %d security rows of the last %d days "
                "(limit %d), %d others of the last %d (limit %d)",
                security, SECURITY_FLOOR_DAYS, limits.security_keep_rows, other, FLOOR_DAYS, limits.keep_rows,
            )  # fmt: skip
        return ids

    def delete(self, ids: list[int]) -> int:
        with self.db.connect() as conn:
            return conn.execute(_DELETE, (json.dumps(ids),)).rowcount

    async def prune(self) -> int:
        """Deletes what is due, in batches, off the event loop; how many rows."""
        if self._from is not None and self.uptime() < self._from:
            return 0
        ids = await asyncio.to_thread(self.due)
        deleted = 0
        for start in range(0, len(ids), BATCH):
            if start:
                await asyncio.sleep(PAUSE_SECONDS)
            deleted += await asyncio.to_thread(self.delete, ids[start : start + BATCH])
        if deleted:
            logger.info("audit log: %d older rows deleted", deleted)
        return deleted

    async def run_loop(self) -> None:
        await asyncio.sleep(FIRST_SECONDS)
        while True:
            try:
                await self.prune()
            except sqlite3.Error:
                logger.warning("audit log: older rows could not be deleted", exc_info=True)
            await asyncio.sleep(EVERY_SECONDS)
