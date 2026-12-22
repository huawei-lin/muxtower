import sqlite3
from datetime import UTC, datetime

from muxtower.infra.db import Database
from muxtower.teams.ports import Release, Task, TeamRecord


class SqliteTeamRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def load(self) -> dict[str, TeamRecord]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM session_team").fetchall()
        return {
            r["session_id"]: TeamRecord(
                r["session_id"],
                r["role"],
                r["note"],
                r["project"],
                bool(r["project_auto"]),
                r["agent_id"],
                r["project_source"],
            )
            for r in rows
        }

    def save(self, record: TeamRecord) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """INSERT INTO session_team (session_id, role, note, project, project_auto, agent_id, updated_at,
                                             project_source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(session_id) DO UPDATE SET role = excluded.role, note = excluded.note,
                       project = excluded.project, project_auto = excluded.project_auto,
                       agent_id = excluded.agent_id, updated_at = excluded.updated_at,
                       project_source = excluded.project_source""",
                (
                    record.session_id, record.role, record.note, record.project, int(record.project_auto),
                    record.agent_id, datetime.now(UTC).isoformat(), record.project_source,
                ),
            )  # fmt: skip

    def rename_project(self, old: str, new: str) -> int:
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE session_team SET project = ?, project_auto = 0, project_source = NULL, updated_at = ?"
                " WHERE project = ?",
                (new, datetime.now(UTC).isoformat(), old),
            )
            return cur.rowcount


KEEP_TASKS = 500
TEXT_KEPT = 200  # of a delivered task's text; a held one is kept whole until it is delivered


def _task(r: sqlite3.Row) -> Task:
    delivered = datetime.fromisoformat(r["delivered_at"]) if r["delivered_at"] else None
    at = datetime.fromisoformat(r["at"])
    return Task(
        r["id"],
        at,
        r["from_id"],
        r["from_label"],
        r["to_id"],
        r["text"],
        r["status"],
        delivered,
        r["held_reason"],
        r["prompt"],
        r["failed"],
        r["typed_id"],
        datetime.fromisoformat(r["failed_before"]) if r["failed_before"] else None,
    )


class SqliteTaskRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def add(self, task: Task) -> Task:
        text = task.text if task.status == "held" else task.text[:TEXT_KEPT]
        with self.db.connect() as conn:
            cur = conn.execute(
                """INSERT INTO team_tasks (at, from_id, from_label, to_id, text, status, delivered_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    task.at.isoformat(), task.from_id, task.from_label, task.to_id, text, task.status,
                    task.delivered_at.isoformat() if task.delivered_at else None,
                ),
            )  # fmt: skip
            task_id = int(cur.lastrowid or 0)
            conn.execute("DELETE FROM team_tasks WHERE id <= ? AND status != 'held'", (task_id - KEEP_TASKS,))
        task.id = task_id
        return task

    def update(self, task: Task) -> None:
        text = task.text if task.status == "held" else task.text[:TEXT_KEPT]
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE team_tasks SET text = ?, status = ?, delivered_at = ?, held_reason = ?, prompt = ?, failed = ?,"
                " typed_id = ?, failed_before = ?"
                " WHERE id = ?",
                (
                    text,
                    task.status,
                    task.delivered_at.isoformat() if task.delivered_at else None,
                    task.held_reason,
                    task.prompt,
                    task.failed,
                    task.typed_id,
                    task.failed_before.isoformat() if task.failed_before else None,
                    task.id,
                ),
            )

    def releases(self) -> dict[str, Release]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM task_releases").fetchall()
        return {
            r["session_id"]: Release(
                datetime.fromisoformat(r["since"]),
                r["step"],
                datetime.fromisoformat(r["due_at"]) if r["due_at"] else None,
                bool(r["asked"]),
                datetime.fromisoformat(r["released_at"]) if r["released_at"] else None,
                datetime.fromisoformat(r["signed_in_at"]) if r["signed_in_at"] else None,
            )
            for r in rows
        }

    def save_release(self, session_id: str, release: Release | None) -> None:
        with self.db.connect() as conn:
            if release is None:
                conn.execute("DELETE FROM task_releases WHERE session_id = ?", (session_id,))
                return
            conn.execute(
                "INSERT OR REPLACE INTO task_releases"
                " (session_id, since, step, due_at, asked, released_at, signed_in_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    session_id,
                    release.since.isoformat(),
                    release.step,
                    release.due_at.isoformat() if release.due_at else None,
                    release.asked,
                    release.released_at.isoformat() if release.released_at else None,
                    release.signed_in_at.isoformat() if release.signed_in_at else None,
                ),
            )

    def held(self) -> list[Task]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM team_tasks WHERE status = 'held' ORDER BY id").fetchall()
        return [_task(r) for r in rows]

    def last_delivered(self) -> list[Task]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM team_tasks WHERE prompt IS NOT NULL AND failed IS NULL AND id IN"
                " (SELECT max(id) FROM team_tasks WHERE status = 'delivered' GROUP BY to_id)"
            ).fetchall()
        return [_task(r) for r in rows]

    def undelivered_as(self, typed_id: str) -> Task | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM team_tasks WHERE typed_id = ? AND status = 'undeliverable'", (typed_id,)
            ).fetchone()
        return _task(row) if row else None

    def involving(self, session_id: str, limit: int) -> list[Task]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM team_tasks WHERE to_id = ? OR from_id = ? ORDER BY id DESC LIMIT ?",
                (session_id, session_id, limit),
            ).fetchall()
        return [_task(r) for r in rows]

    def since(self, at: datetime, limit: int) -> list[Task]:
        """Every task sent since `at`, oldest first, at most the `limit` newest."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM team_tasks WHERE at >= ? ORDER BY id DESC LIMIT ?", (at.isoformat(), limit)
            ).fetchall()
        return [_task(r) for r in reversed(rows)]

    def latest_to(self, session_ids: list[str], each: int) -> dict[str, list[Task]]:
        found: dict[str, list[Task]] = {}
        with self.db.connect() as conn:
            for session_id in session_ids:
                rows = conn.execute(
                    "SELECT * FROM team_tasks WHERE to_id = ? ORDER BY id DESC LIMIT ?", (session_id, each)
                ).fetchall()
                if rows:
                    found[session_id] = [_task(r) for r in rows]
        return found
