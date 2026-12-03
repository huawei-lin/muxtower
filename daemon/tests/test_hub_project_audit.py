import json
import sqlite3
from contextlib import closing
from pathlib import Path

from muxtower.infra.db import Database
from muxtower.teams.ports import TeamRecord
from muxtower.teams.repository import SqliteTeamRepository


def test_hub_project_audit_reads_candidate_names_without_changing_them(tmp_path: Path) -> None:
    db = Database(tmp_path / "fixture.sqlite")
    db.migrate()
    teams = SqliteTeamRepository(db)
    projects = [
        ("build-box~worker", "acme/hub-shop", True),
        ("build-box~manual", "Owner choice", False),
        ("cse_remote", "acme/remote-shop", True),
        ("cse_archived", "acme/old-shop", True),
        ("old-box~gone", "acme/gone", True),
        ("placed", "acme/placed", True),
        ("local", "acme/local", True),
    ]
    for sid, project, auto in projects:
        teams.save(TeamRecord(sid, project=project, project_auto=auto, project_source="git remote" if auto else None))
    with db.connect() as conn:
        reports = [
            "unrecognized entry",
            {"id": "worker", "source": "launched", "on_host": True, "project": "acme/node-shop"},
            {"id": "manual", "source": "launched", "on_host": True, "project": "acme/node-shop"},
            {"id": "cse_remote", "source": "remote_control", "on_host": True, "project": "acme/remote-shop"},
        ]
        conn.execute(
            "INSERT INTO nodes (name, token_hash, joined_at, sessions) VALUES (?, ?, '', ?)",
            ("build-box", "fixture", json.dumps(reports)),
        )
        conn.execute(
            "INSERT INTO archived_sessions (session_id, session, archived_at) VALUES (?, ?, '')",
            ("cse_archived", json.dumps({"node": "build-box", "on_host": True})),
        )
        conn.executemany(
            "INSERT INTO session_marks (session_id, machine) VALUES (?, ?)",
            [("placed", "build-box"), ("local", "hub")],
        )

    query = (Path(__file__).resolve().parents[2] / "docs" / "hub-project-audit.sql").read_text()
    with closing(sqlite3.connect(db.path.as_uri() + "?mode=ro", uri=True)) as reader:
        rows = reader.execute(query, {"hub_name": "hub"}).fetchall()
    assert rows == [
        ("build-box~worker", "acme/hub-shop", "git remote", "build-box", "node report", 1, "acme/node-shop", 1),
        ("cse_remote", "acme/remote-shop", "git remote", "build-box", "node report", 1, "acme/remote-shop", 0),
        ("cse_archived", "acme/old-shop", "git remote", "build-box", "archive", 1, None, None),
        ("old-box~gone", "acme/gone", "git remote", "old-box", "node id", None, None, None),
        ("placed", "acme/placed", "git remote", "build-box", "manual placement", None, None, None),
    ]
    assert {sid: r.project for sid, r in teams.load().items()} == {sid: project for sid, project, _ in projects}
