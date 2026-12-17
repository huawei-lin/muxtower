"""The update check's one row (`update_check`): what PyPI said last, and the owner's dismissal."""

import json
from datetime import datetime

from muxtower.infra.db import Database
from muxtower.updates.models import UpdateRun
from muxtower.updates.ports import Known


def _time(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


def _text(when: datetime | None) -> str | None:
    return when.isoformat() if when else None


class SqliteKnownStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def load(self) -> Known:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM update_check WHERE id = 1").fetchone()
        if row is None:
            return Known()
        return Known(
            asked_at=_time(row["asked_at"]),
            answered_at=_time(row["answered_at"]),
            releases={v: datetime.fromisoformat(t) for v, t in json.loads(row["releases"] or "{}").items()},
            important=json.loads(row["important"] or "{}"),
            dismissed_at=_time(row["dismissed_at"]),
            dismissed_latest=row["dismissed_latest"],
        )

    def save(self, known: Known) -> None:
        releases = json.dumps({v: t.isoformat() for v, t in known.releases.items()})
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO update_check (id, asked_at, answered_at, releases, important, dismissed_at,"
                " dismissed_latest) VALUES (1, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET"
                " asked_at = excluded.asked_at, answered_at = excluded.answered_at, releases = excluded.releases,"
                " important = excluded.important, dismissed_at = excluded.dismissed_at,"
                " dismissed_latest = excluded.dismissed_latest",
                (_text(known.asked_at), _text(known.answered_at), releases, json.dumps(known.important),
                 _text(known.dismissed_at), known.dismissed_latest),
            )  # fmt: skip


class SqliteRunStore:
    """The last update run (`update_run`, one row): read by the new process to say whether it worked."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def load(self) -> UpdateRun | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT data FROM update_run WHERE id = 1").fetchone()
        if row is None:
            return None
        try:
            return UpdateRun.model_validate_json(row["data"])
        except ValueError:  # a shape an older or newer release wrote: forgotten, never a failure
            return None

    def save(self, run: UpdateRun) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO update_run (id, data) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET data = excluded.data",
                (run.model_dump_json(),),
            )
