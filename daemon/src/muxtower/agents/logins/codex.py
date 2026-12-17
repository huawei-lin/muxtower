from pathlib import Path
from typing import Any

from muxtower.agents.logins.files import CachedLabel, expiry_status, read_login, token_present
from muxtower.agents.logins.ports import LoginStatus, ScopedProcesses
from muxtower.subscriptions.credentials import jwt_claims


def check(root: Path, now: float) -> LoginStatus:
    data = read_login(root / "auth.json")
    if isinstance(data, LoginStatus):
        return data
    tokens = data.get("tokens")
    if data.get("auth_mode") == "apikey" or not isinstance(tokens, dict):
        return LoginStatus.PRESENT if token_present(data.get("OPENAI_API_KEY")) else LoginStatus.MISSING
    access, refresh = tokens.get("access_token"), tokens.get("refresh_token")
    if not (token_present(access) or token_present(refresh)):
        return LoginStatus.MISSING
    expiry = jwt_claims(access).get("exp") if isinstance(access, str) else None
    return expiry_status(expiry, now, refresh)


def read_label(data: dict[str, Any]) -> str | None:
    tokens = data.get("tokens")
    if data.get("auth_mode") != "apikey" and isinstance(tokens, dict):
        token = tokens.get("id_token")
        if isinstance(token, str) and token.count(".") == 2:
            email = jwt_claims(token).get("email")
            if isinstance(email, str) and email:
                return email
    return "API key" if data.get("OPENAI_API_KEY") else None


def label(root: Path) -> CachedLabel:
    return CachedLabel(root / "auth.json", read_label)


def processes(root: Path, proc: Path, binary: str) -> ScopedProcesses:
    from muxtower.agents.codex.processes import CodexProcesses

    reader = CodexProcesses(root, proc, shared=False, binary=binary)
    return ScopedProcesses(reader, reader.transcript_for)
