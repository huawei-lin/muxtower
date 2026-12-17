"""Activity across the database upgrade and concurrent writers."""

import json
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from muxtower.infra.db import Database
from muxtower.sessions.repository import SqliteSessionRepository

OLD = datetime(2024, 1, 1, tzinfo=UTC)
RECENT = datetime(2024, 2, 1, tzinfo=UTC)


def test_upgrade_and_out_of_order_updates(tmp_path: Path) -> None:
    db = Database(tmp_path / "old.db")
    db.migrate()
    with db.connect() as conn:
        conn.execute("DELETE FROM schema_migrations WHERE version = '065_session_activity'")
        conn.execute("ALTER TABLE sessions DROP COLUMN activity_at")
        for sid in ("one", "two"):
            conn.execute(
                """INSERT INTO sessions (id, name, runtime, cwd, source, socket, tmux_session, pane_id,
                                         auto_approve, created_at, hook_state)
                   VALUES (?, 'work', 'codex', '/work', 'launched', 'muxtower', 'work', ?, 0, ?, ?)""",
                (sid, sid, OLD.isoformat(), json.dumps({"state": "idle", "age": 0})),
            )
        conn.execute("INSERT INTO session_marks (session_id, finished_at) VALUES ('one', ?)", (RECENT.isoformat(),))
    db.migrate()
    repo = SqliteSessionRepository(db)
    stale = repo.get("one")
    assert stale and stale.activity_at == RECENT
    second = repo.get("two")
    assert second and second.activity_at is None and second.created_at == OLD
    repo.screen_activity("two", OLD - timedelta(days=1))
    repo.save_hook_state("two", None, OLD - timedelta(seconds=1))
    assert repo.get("two") == second
    latest = RECENT + timedelta(microseconds=1)
    repo.save_hook_state("one", None, latest.astimezone(timezone(-timedelta(hours=5))))
    repo.screen_activity("one", RECENT)
    repo.save_hook_state("one", None, OLD)
    repo.upsert(stale)
    kept = repo.get("one")
    assert kept and kept.activity_at == latest
