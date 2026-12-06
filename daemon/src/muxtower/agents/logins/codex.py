from pathlib import Path

from muxtower.agents.logins.files import expiry_status, read_login, token_present
from muxtower.agents.logins.ports import LoginStatus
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
