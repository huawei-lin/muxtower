import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from muxtower.agents.account_config import valid_accounts
from muxtower.agents.logins import claude, codex
from muxtower.agents.logins.ports import LoginStatus
from muxtower.config import Settings
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.models import CreateSession


def test_bad_account_entries_leave_valid_entries_available(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    runtimes = load_runtimes(None)
    work = {"id": "work", "runtime": "codex", "config_dir": tmp_path / "work"}
    settings = Settings(
        accounts=[
            "malformed",
            {**work, "id": "default"},
            {**work, "id": "relative", "config_dir": "relative"},
            {**work, "id": "unsupported", "runtime": "generic"},
            work,
            {**work, "config_dir": tmp_path / "other"},
            {**work, "id": "duplicate-root"},
            {**work, "id": "default-root", "config_dir": tmp_path / "default"},
            {**work, "id": "claude", "runtime": "claude-code", "config_dir": tmp_path / "claude"},
        ]
    )
    accepted = valid_accounts(
        settings.accounts, runtimes, tmp_path, {"CODEX_HOME": str(tmp_path / "default")}, "darwin"
    )
    assert [entry.id for entry in accepted] == ["work"]
    for reason in (
        "entry",
        "reserved",
        "absolute",
        "does not support accounts",
        "duplicate account ID",
        "shares a login folder",
        "unsupported on darwin",
    ):
        assert reason in caplog.text
    assert Settings(accounts="malformed").accounts == []


def test_daemon_advertises_and_launches_valid_account_after_skipping_bad_entries(make_app, tmp_path: Path) -> None:
    root = tmp_path / "work"
    root.mkdir()
    (root / "auth.json").write_text(json.dumps({"OPENAI_API_KEY": "synthetic"}))
    app = make_app(
        accounts=[
            {"id": "invalid", "runtime": "generic", "config_dir": tmp_path / "invalid"},
            {"id": "work", "runtime": "codex", "config_dir": root},
        ]
    )
    assert [entry.id for entry in app.state.sessions.account_infos()] == ["work"]
    made = app.state.sessions.create(CreateSession(runtime="codex", account_id="work", cwd=str(tmp_path)))
    assert made.account_id == "work"


def test_claude_login_preflight(tmp_path: Path) -> None:
    path = tmp_path / ".credentials.json"
    assert claude.check(tmp_path, 2000) is LoginStatus.MISSING
    path.write_text("{")
    assert claude.check(tmp_path, 2000) is LoginStatus.UNREADABLE
    login = {"accessToken": "synthetic", "expiresAt": 1_000_000}
    path.write_text(json.dumps({"claudeAiOauth": login}))
    assert claude.check(tmp_path, 2000) is LoginStatus.EXPIRED
    login["refreshToken"] = "synthetic"
    path.write_text(json.dumps({"claudeAiOauth": login}))
    assert claude.check(tmp_path, 2000) is LoginStatus.PRESENT


def test_codex_login_preflight(tmp_path: Path) -> None:
    path = tmp_path / "auth.json"
    assert codex.check(tmp_path, 2000) is LoginStatus.MISSING
    path.write_text(json.dumps({"tokens": {"access_token": "header.eyJleHAiOjEwMDB9.signature"}}))
    assert codex.check(tmp_path, 2000) is LoginStatus.EXPIRED
    path.write_text(json.dumps({"tokens": {"access_token": "opaque"}}))
    assert codex.check(tmp_path, 2000) is LoginStatus.PRESENT
    path.write_text(json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": "synthetic"}))
    assert codex.check(tmp_path, 2000) is LoginStatus.PRESENT


def test_create_session_rejects_unknown_fields() -> None:
    assert CreateSession(runtime="codex").account_id is None
    with pytest.raises(ValidationError, match="Extra inputs"):
        CreateSession.model_validate({"runtime": "codex", "account": "work"})
