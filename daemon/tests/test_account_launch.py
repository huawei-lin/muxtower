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


def test_batch_recovers_other_accounts_when_one_login_is_missing(
    make_app: Callable[..., FastAPI],
    tmp_path: Path,
) -> None:
    roots = [tmp_path / label for label in ("work", "personal")]
    for root in roots:
        root.mkdir()
        (root / "auth.json").write_text(json.dumps({"OPENAI_API_KEY": "synthetic"}))
    app = make_app(accounts=[{"id": root.name, "runtime": "codex", "config_dir": root} for root in roots])
    _, token = app.state.tokens.create("phone")
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    ids = []
    for root in roots:
        response = client.post("/v1/sessions", json={"runtime": "codex", "cwd": str(tmp_path), "account_id": root.name})
        assert response.status_code == 201
        session_id = response.json()["id"]
        app.state.sessions.interrupt(app.state.sessions.repo.get(session_id))
        ids.append(session_id)
    (roots[0] / "auth.json").unlink()
    response = client.post("/v1/recovery", json={"session_ids": ids})
    assert response.status_code == 409
    batch = response.json()["recovery"]
    assert batch["started"] == [ids[1]]
    assert batch["failures"][0]["session_id"] == ids[0]
    assert batch["failures"][0]["error"]["code"] == "agent_login_missing"
    assert app.state.sessions.repo.get(ids[0]).interrupted_at is not None
    assert app.state.sessions.repo.get(ids[1]).interrupted_at is None


def test_default_resume_looks_in_the_current_home(
    make_app: Callable[..., FastAPI],
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original, current = tmp_path / "original", tmp_path / "current"
    agent = "0f0e0d0c-0000-4000-8000-00000000abcd"
    for root in (original, current):
        (root / "projects" / "-work").mkdir(parents=True)
    (original / "projects" / "-work" / f"{agent}.jsonl").write_text("{}\n")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(original))
    app = make_app()
    _, token = app.state.tokens.create("phone")
    client = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    opened = client.post("/v1/sessions", json={"runtime": "claude-code", "cwd": str(tmp_path)})
    assert opened.status_code == 201 and opened.json()["account_id"] is None
    session_id = opened.json()["id"]
    record = app.state.sessions.repo.get(session_id)
    record.agent_id = agent
    tmux.panes.pop((record.pane.socket, record.pane.pane_id))
    app.state.sessions.interrupt(record)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(current))
    recovered = TestClient(make_app(), headers=client.headers)
    refused = recovered.post("/v1/recovery", json={"session_ids": [session_id]})
    assert refused.status_code == 409
    assert "current Default login folder" in refused.json()["detail"]
    assert not tmux.panes
    (current / "projects" / "-work" / f"{agent}.jsonl").write_text("{}\n")
    assert recovered.post("/v1/recovery", json={"session_ids": [session_id]}).status_code == 200


def test_default_check_requires_configured_accounts_and_matching_tmux_environment(
    make_app: Callable[..., FastAPI],
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    default = tmp_path / "default"
    default.mkdir()
    (default / "auth.json").write_text(json.dumps({"tokens": {"access_token": "header.eyJleHAiOjF9.signature"}}))
    monkeypatch.setenv("CODEX_HOME", str(default))
    for name in ("OPENAI_API_KEY", "CODEX_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    request = {"runtime": "codex", "cwd": str(tmp_path)}
    unconfigured = make_app()
    _, token = unconfigured.state.tokens.create("phone")
    assert (
        TestClient(unconfigured)
        .post("/v1/sessions", json=request, headers={"Authorization": f"Bearer {token}"})
        .status_code
        == 201
    )

    configured = make_app(accounts=[{"id": "work", "runtime": "codex", "config_dir": tmp_path / "work"}])
    _, token = configured.state.tokens.create("phone")
    client = TestClient(configured, headers={"Authorization": f"Bearer {token}"})
    refused = client.post("/v1/sessions", json=request)
    assert refused.status_code == 409 and refused.json()["code"] == "agent_login_expired"
    assert refused.json()["login"]["login_command"] == f"CODEX_HOME={default} codex login"

    tmux.launch_environment = {"HOME": str(Path.home()), "CODEX_HOME": str(tmp_path / "other")}
    assert client.post("/v1/sessions", json=request).status_code == 201
    tmux.launch_environment = {"HOME": str(Path.home()), "CODEX_HOME": str(default), "OPENAI_API_KEY": "synthetic"}
    assert client.post("/v1/sessions", json=request).status_code == 201
