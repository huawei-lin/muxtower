"""The account each agent on this machine runs as, so sessions of different accounts can be told apart
(two Claude accounts, Claude Code with an API key, Codex). Read from the agents' own login files, for
who is logged in only: no token is kept, logged or sent anywhere. Re-read when a file changes.

Claude Code (and its Remote Control sessions): `~/.claude.json` names the claude.ai account it signed in
with; without one, an API key (`ANTHROPIC_API_KEY`) is "API key". Codex: `~/.codex/auth.json` holds a
ChatGPT sign-in, whose ID token names its email, or an API key."""

import os
from collections.abc import Mapping
from pathlib import Path

from muxtower.agents.home import claude_metadata, codex_home
from muxtower.agents.logins import claude, codex
from muxtower.agents.logins.files import CachedLabel
from muxtower.runtimes.spec import RuntimeConfig, builtin_spec
from muxtower.sessions.models import Session
from muxtower.sessions.ports import SessionSource

API_KEY = "API key"


class Accounts:
    def __init__(
        self,
        home: Path | None = None,
        env: Mapping[str, str] | None = None,
        claude_config: Path | None = None,
        runtimes: Mapping[str, RuntimeConfig] | None = None,
    ) -> None:
        home = home or Path.home()
        self.env = os.environ if env is None else env
        specs = runtimes or {}
        claude_spec = specs.get("claude-code") or builtin_spec("claude-code")
        self._claude_spec = claude_spec if claude_spec.account_home_env else builtin_spec("claude-code")
        self._claude = CachedLabel(claude_config or claude_metadata(home, self.env, claude_spec), claude.read_label)
        self._codex = codex.label(codex_home(home, self.env, specs.get("codex")))

    def claude_email(self) -> str | None:
        if any(self.env.get(name) for name in self._claude_spec.auth_overrides):
            return None
        return self._claude()

    def claude_login_label(self) -> str | None:
        return self.claude_email() or (API_KEY if self.env.get("ANTHROPIC_API_KEY") else None)

    def claude(self) -> str | None:
        return self._claude() or (API_KEY if self.env.get("ANTHROPIC_API_KEY") else None)

    def codex(self) -> str | None:
        return self._codex()

    def __call__(self, session: Session) -> str | None:
        if session.runtime == "codex" or session.source in (SessionSource.CODEX, SessionSource.CODEX_SHARED):
            return self.codex()
        if session.runtime.startswith("claude") or session.source == SessionSource.REMOTE_CONTROL:
            return self.claude()
        return None
