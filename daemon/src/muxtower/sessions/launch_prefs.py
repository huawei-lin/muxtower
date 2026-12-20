"""Per-runtime remembered model and effort choices for new sessions on this machine.

Stored in SQLite (`launch_prefs`, migration 067) so every device (phone, desktop) sees the owner's last
selection for each `(machine, runtime)` pair. Updated only on owner-initiated session starts, never by
MCP sub-agent starts or CLI runs."""

from dataclasses import dataclass
from datetime import UTC, datetime

from muxtower.infra.db import Database


@dataclass(frozen=True)
class LaunchPref:
    model: str = ""
    effort: str = ""


class LaunchPrefsStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def get(self, runtime: str) -> LaunchPref:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT model, effort FROM launch_prefs WHERE runtime = ?",
                (runtime,),
            ).fetchone()
        if row is None:
            return LaunchPref()
        return LaunchPref(model=str(row["model"] or ""), effort=str(row["effort"] or ""))

    def all(self) -> dict[str, LaunchPref]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT runtime, model, effort FROM launch_prefs").fetchall()
        return {
            str(row["runtime"]): LaunchPref(model=str(row["model"] or ""), effort=str(row["effort"] or ""))
            for row in rows
        }

    def save(self, runtime: str, *, model: str | None = None, effort: str | None = None) -> LaunchPref:
        """Persists any non-None field for `runtime`, keeping the other field as previously stored."""
        now = datetime.now(UTC).isoformat()
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT model, effort FROM launch_prefs WHERE runtime = ?",
                (runtime,),
            ).fetchone()
            current_model = str(row["model"] or "") if row is not None else ""
            current_effort = str(row["effort"] or "") if row is not None else ""
            next_model = current_model if model is None else model
            next_effort = current_effort if effort is None else effort
            conn.execute(
                "INSERT INTO launch_prefs (runtime, model, effort, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(runtime) DO UPDATE SET model = excluded.model, effort = excluded.effort, "
                "updated_at = excluded.updated_at",
                (runtime, next_model, next_effort, now),
            )
            conn.commit()
        return LaunchPref(model=next_model, effort=next_effort)
