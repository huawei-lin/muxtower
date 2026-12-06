import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from muxtower.agents.account_config import validate_accounts
from muxtower.agents.logins import claude, codex
from muxtower.agents.logins.ports import LoginStatus
from muxtower.config import Settings
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.models import CreateSession


def test_accounts_validate_against_runtimes(tmp_path: Path) -> None:
    runtimes = load_runtimes(None)
    entry = {"id": "work", "runtime": "claude-code", "config_dir": tmp_path / "work"}
    settings = Settings(accounts=[entry])
    validate_accounts(settings.accounts, runtimes, tmp_path, {}, "linux")
    with pytest.raises(ValueError, match="does not support explicit accounts"):
        validate_accounts(settings.accounts, runtimes, tmp_path, {}, "darwin")
    with pytest.raises(ValueError, match="shares a login folder"):
        validate_accounts(
            settings.accounts, runtimes, tmp_path, {"CLAUDE_CONFIG_DIR": str(entry["config_dir"])}, "linux"
        )
    with pytest.raises(ValidationError, match="duplicate account ID"):
        Settings(accounts=[entry, entry])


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
