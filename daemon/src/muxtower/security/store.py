"""The incidents and what the owner was told of them, in SQLite (`067_security_incidents.sql`)."""

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from pydantic import TypeAdapter

from muxtower.infra.db import Database
from muxtower.security.models import (
    KEPT_DAYS,
    AddressCount,
    IncidentState,
    KindCount,
    SecurityIncident,
)

_KINDS = TypeAdapter(list[KindCount])
OWN = ""  # `security_notices.daemon` for this daemon's own incidents


@dataclass(frozen=True)
class Notice:
    daemon: str
    incident_id: int
    inbox_item_id: int | None
    pushed_step: int
    dismissed: bool


def _incident(row: sqlite3.Row, addresses: list[AddressCount]) -> SecurityIncident:
    closed = row["closed_at"]
    return SecurityIncident(
        incident_id=row["id"], state=IncidentState.CLOSED if closed else IncidentState.OPEN,
        opened_at=datetime.fromisoformat(row["opened_at"]), last_at=datetime.fromisoformat(row["last_at"]),
        closed_at=datetime.fromisoformat(closed) if closed else None, attempts=row["attempts"],
        attempts_last_hour=0, peak_10min=row["peak_10min"], peak_at=datetime.fromisoformat(row["peak_at"]),
        addresses=addresses, addresses_distinct=row["addresses_distinct"],
        addresses_capped=bool(row["addresses_capped"]), other_attempts=row["other_attempts"],
        by_kind=_KINDS.validate_json(row["by_kind"]),
    )  # fmt: skip


def _address(row: sqlite3.Row) -> AddressCount:
    return AddressCount(
        address=row["address"], kind=row["kind"], via_proxy=bool(row["via_proxy"]),
        unforwarded=bool(row["unforwarded"]), attempts=row["attempts"],
        first_at=datetime.fromisoformat(row["first_at"]), last_at=datetime.fromisoformat(row["last_at"]),
    )  # fmt: skip


class IncidentStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def write(self, incident: SecurityIncident) -> int:
        """Stores it whole (a new one when its id is 0); its id."""
        values = (
            incident.opened_at.isoformat(), incident.last_at.isoformat(),
            incident.closed_at.isoformat() if incident.closed_at else None, incident.attempts,
            _KINDS.dump_json(incident.by_kind).decode(), incident.peak_10min, incident.peak_at.isoformat(),
            incident.other_attempts, incident.addresses_distinct, int(incident.addresses_capped),
        )  # fmt: skip
        with self.db.connect() as conn:
            if incident.incident_id:
                conn.execute(
                    "UPDATE security_incidents SET opened_at = ?, last_at = ?, closed_at = ?, attempts = ?,"
                    " by_kind = ?, peak_10min = ?, peak_at = ?, other_attempts = ?, addresses_distinct = ?,"
                    " addresses_capped = ? WHERE id = ?",
                    (*values, incident.incident_id),
                )
                incident_id = incident.incident_id
            else:
                cursor = conn.execute(
                    "INSERT INTO security_incidents (opened_at, last_at, closed_at, attempts, by_kind, peak_10min,"
                    " peak_at, other_attempts, addresses_distinct, addresses_capped) VALUES (?, ?, ?, ?, ?, ?, ?, ?,"
                    " ?, ?)",
                    values,
                )
                incident_id = int(cursor.lastrowid or 0)
            conn.execute("DELETE FROM security_incident_addresses WHERE incident_id = ?", (incident_id,))
            conn.executemany(
                "INSERT INTO security_incident_addresses (incident_id, address, kind, via_proxy, unforwarded,"
                " attempts, first_at, last_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        incident_id,
                        a.address,
                        a.kind.value,
                        int(a.via_proxy),
                        int(a.unforwarded),
                        a.attempts,
                        a.first_at.isoformat(),
                        a.last_at.isoformat(),
                    )  # fmt: skip
                    for a in incident.addresses
                ],
            )
        return incident_id

    def _addresses(self, conn: sqlite3.Connection, incident_id: int) -> list[AddressCount]:
        rows = conn.execute(
            "SELECT * FROM security_incident_addresses WHERE incident_id = ? ORDER BY attempts DESC, first_at",
            (incident_id,),
        ).fetchall()
        return [_address(r) for r in rows]

    def get(self, incident_id: int) -> SecurityIncident | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM security_incidents WHERE id = ?", (incident_id,)).fetchone()
            return _incident(row, self._addresses(conn, incident_id)) if row else None

    def open_one(self) -> SecurityIncident | None:
        """The incident left open (by a stop or a crash), if any: the newest."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM security_incidents WHERE closed_at IS NULL ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return _incident(row, self._addresses(conn, row["id"])) if row else None

    def page(self, before: int | None, limit: int) -> tuple[list[SecurityIncident], int | None]:
        """Newest first, ids below `before`; and the `before` of the next page, if there is one."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM security_incidents WHERE id < ? ORDER BY id DESC LIMIT ?",
                (before if before is not None else 2**62, limit + 1),
            ).fetchall()
            found = [_incident(r, self._addresses(conn, r["id"])) for r in rows[:limit]]
        return found, (found[-1].incident_id if len(rows) > limit else None)

    def prune(self, now: datetime) -> int:
        """Deletes incidents closed more than KEPT_DAYS ago (and what was told of them); how many."""
        before = (now - timedelta(days=KEPT_DAYS)).isoformat()
        with self.db.connect() as conn:
            ids = [r["id"] for r in conn.execute("SELECT id FROM security_incidents WHERE closed_at < ?", (before,))]
            for incident_id in ids:
                conn.execute("DELETE FROM security_incident_addresses WHERE incident_id = ?", (incident_id,))
                conn.execute("DELETE FROM security_incidents WHERE id = ?", (incident_id,))
            conn.execute("DELETE FROM security_notices WHERE told_at < ?", (before,))
        return len(ids)

    # --- what the owner was told -------------------------------------------------------------------------

    def notice(self, daemon: str, incident_id: int) -> Notice | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM security_notices WHERE daemon = ? AND incident_id = ?", (daemon, incident_id)
            ).fetchone()
        if row is None:
            return None
        return Notice(
            row["daemon"], row["incident_id"], row["inbox_item_id"], row["pushed_step"], bool(row["dismissed"])
        )

    def set_notice(self, notice: Notice, at: datetime) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO security_notices (daemon, incident_id, inbox_item_id, pushed_step, dismissed, told_at)"
                " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (daemon, incident_id) DO UPDATE SET"
                " inbox_item_id = excluded.inbox_item_id, pushed_step = excluded.pushed_step,"
                " dismissed = excluded.dismissed, told_at = excluded.told_at",
                (
                    notice.daemon,
                    notice.incident_id,
                    notice.inbox_item_id,
                    notice.pushed_step,
                    int(notice.dismissed),
                    at.isoformat(),
                ),  # fmt: skip
            )
