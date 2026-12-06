from pathlib import Path

from muxtower.agents.logins.files import expiry_status, read_login, token_present
from muxtower.agents.logins.ports import LoginStatus


def check(root: Path, now: float) -> LoginStatus:
    data = read_login(root / ".credentials.json")
    if isinstance(data, LoginStatus):
        return data
    oauth = data.get("claudeAiOauth")
    if not isinstance(oauth, dict):
        return LoginStatus.MISSING
    access, refresh = oauth.get("accessToken"), oauth.get("refreshToken")
    if not (token_present(access) or token_present(refresh)):
        return LoginStatus.MISSING
    return expiry_status(oauth.get("expiresAt"), now * 1000, refresh)
