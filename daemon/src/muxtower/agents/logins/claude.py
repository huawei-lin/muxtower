from pathlib import Path
from typing import Any

from muxtower.agents.logins.files import CachedLabel, expiry_status, read_login, token_present
from muxtower.agents.logins.ports import LoginStatus, ScopedProcesses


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


def read_label(data: dict[str, Any]) -> str | None:
    account = data.get("oauthAccount")
    email = account.get("emailAddress") if isinstance(account, dict) else None
    return email if isinstance(email, str) and email else None


def label(root: Path) -> CachedLabel:
    return CachedLabel(root / ".claude.json", read_label)


def label_root(home: Path, root: Path, moved: bool) -> Path:
    """`.claude.json` sits in the user's home, unless CLAUDE_CONFIG_DIR moved it into that folder."""
    return root if moved else home


def processes(root: Path, proc: Path, binary: str) -> ScopedProcesses:
    from muxtower.sessions.claude_processes import ClaudeProcesses

    reader = ClaudeProcesses(root, proc)

    def transcript(agent_id: str) -> str | None:
        reader.stamp()
        return reader.transcript_for(agent_id)

    return ScopedProcesses(reader, transcript)
