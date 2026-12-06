import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.fakes import FakeTmux


def test_launch_restore_and_recover_account(
    make_app: Callable[..., FastAPI],
    tmux: FakeTmux,
    tmp_path: Path,
) -> None:
    roots = {label: tmp_path / label for label in ("work", "personal")}
    for root in roots.values():
        root.mkdir()
        (root / "auth.json").write_text(json.dumps({"OPENAI_API_KEY": "synthetic"}))
    app = make_app(
        accounts=[
            {"id": label, "runtime": "codex", "config_dir": root, "label": label} for label, root in roots.items()
        ]
    )
    _, token = app.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {token}"}
    client = TestClient(app)
    sessions = app.state.sessions
    started = {}
    for label, root in roots.items():
        response = client.post(
            "/v1/sessions",
            headers=auth,
            json={
                "runtime": "codex",
                "cwd": str(tmp_path),
                "account_id": label,
            },
        )
        assert response.status_code == 201, response.json()
        session = response.json()
        assert session["account_id"] == session["account"] == label
        record = sessions.repo.get(session["id"])
        started[label] = record
        pane = tmux.pane(record.pane)
        assert pane.env["CODEX_HOME"] == str(root)
        assert "CLAUDE_CONFIG_DIR" not in pane.env
        assert "-c" in pane.argv and "OPENAI_API_KEY" in pane.argv

    record = started["work"]
    sessions.repo.delete(record.id)
    app.state.monitor.tick()
    assert sessions.repo.get(record.id).account == record.account

    tmux.panes.pop((record.pane.socket, record.pane.pane_id))
    record.interrupted_at = datetime.now(UTC)
    sessions.repo.upsert(record)
    (roots["work"] / "auth.json").unlink()
    blocked = client.post("/v1/recovery", headers=auth, json={"session_ids": [record.id]})
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "agent_login_missing"
    assert blocked.json()["login"]["account_id"] == "work"
    assert sessions.repo.get(record.id).interrupted_at
    assert len(tmux.panes) == 1

    (roots["work"] / "auth.json").write_text(json.dumps({"OPENAI_API_KEY": "synthetic"}))
    tmux.exits_with = "synthetic startup failure"
    failed = client.post("/v1/recovery", headers=auth, json={"session_ids": [record.id]})
    assert failed.status_code == 409 and sessions.repo.get(record.id).interrupted_at
    recovered = client.post("/v1/recovery", headers=auth, json={"session_ids": [record.id]})
    assert recovered.status_code == 200
    assert recovered.json()[0]["account_id"] == "work"
    assert tmux.pane(sessions.repo.get(record.id).pane).env["CODEX_HOME"] == str(roots["work"])


def test_archived_resume_uses_only_the_bound_claude_home(
    make_app: Callable[..., FastAPI],
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    default, explicit = tmp_path / "default", tmp_path / "work"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(default))
    agent = "0f0e0d0c-0000-4000-8000-00000000abcd"
    for root in (default, explicit):
        (root / "projects" / "-work").mkdir(parents=True)
        (root / "projects" / "-work" / f"{agent}.jsonl").write_text("{}\n")
    (explicit / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"accessToken": "synthetic"}}))
    app = make_app(accounts=[{"id": "work", "runtime": "claude-code", "config_dir": explicit}])
    _, token = app.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {token}"}
    client = TestClient(app)
    opened = client.post(
        "/v1/sessions",
        headers=auth,
        json={
            "runtime": "claude-code",
            "cwd": str(tmp_path),
            "account_id": "work",
        },
    )
    assert opened.status_code == 201
    session_id = opened.json()["id"]
    record = app.state.sessions.repo.get(session_id)
    record.agent_id = agent
    app.state.sessions.interrupt(record)
    app.state.archiver.archive(session_id)
    archive = app.state.archiver.archive_store.record(session_id)
    assert archive.transcript == str(explicit / "projects" / "-work" / f"{agent}.jsonl")
    archived = archive
    Path(archive.transcript).unlink()
    denied = client.post(f"/v1/sessions/{session_id}/resume", headers=auth)
    assert denied.status_code == 409 and app.state.archiver.archive_store.record(session_id) == archived
    Path(archive.transcript).write_text("{}\n")
    app.state.recovery.resumability._found.clear()
    recovered = client.post(f"/v1/sessions/{session_id}/resume", headers=auth)
    assert recovered.status_code == 200
    assert recovered.json()["account_id"] == "work"
    assert any(pane.env.get("CLAUDE_CONFIG_DIR") == str(explicit) for pane in tmux.panes.values())
