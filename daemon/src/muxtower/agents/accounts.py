"""The account each agent on this machine runs as, so sessions of different accounts can be told apart
(two Claude accounts, Claude Code with an API key, Codex). Read from the agents' own login files, for
who is logged in only: no token is kept, logged or sent anywhere. Re-read when a file changes.

Every runtime alike: its spec's `login_check` names its login adapter (`agents/logins/registry.py`), whose
`label` reads the account from the runtime's home (`agents/home.py`), or from where `label_root` says for
the daemon's own environment; with no sign-in, an `api_key_vars` variable set makes it "API key". A
session's runtime is the one its source runs (Remote Control: Claude Code; headless Codex: Codex)."""

import os
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from muxtower.agents.home import account_spec, agent_home, home_moved, shipped_spec
from muxtower.agents.logins.ports import LoginAdapter, LoginStatus
from muxtower.agents.logins.registry import LOGIN_ADAPTERS
from muxtower.runtimes.spec import RuntimeConfig
from muxtower.sessions.models import Session

API_KEY = "API key"


def signed_in(spec: RuntimeConfig, home: Path | None = None, env: Mapping[str, str] | None = None) -> bool:
    """Whether a session of this runtime started in the daemon's own environment would find a login: its login
    check says present, or an API key (or another override the file reader cannot see) is set, or it has no
    login check to ask (only installed, then). Reads whether the login is there, never what it holds."""
    env = os.environ if env is None else env
    spec = account_spec(spec)
    adapter = LOGIN_ADAPTERS.get(spec.login_check or "")
    if adapter is None or sys.platform in adapter.unsupported_platforms:
        return True
    if any(env.get(name) for name in (*adapter.api_key_vars, *spec.auth_overrides)):
        return True
    root = agent_home(spec, home or Path.home(), env)
    return root is not None and adapter.check(root, time.time()) is LoginStatus.PRESENT


class Accounts:
    def __init__(
        self,
        home: Path | None = None,
        env: Mapping[str, str] | None = None,
        runtimes: Mapping[str, RuntimeConfig] | None = None,
    ) -> None:
        self.home = home or Path.home()
        self.env = os.environ if env is None else env
        self.specs = runtimes or {}
        self._readers: dict[str, Callable[[], str | None]] = {}

    def spec(self, runtime: str) -> RuntimeConfig | None:
        """The spec whose account fields say where the runtime's login is (`agents/home.py` account_spec:
        an owner's copy that turned accounts off still runs as the login in the shipped home)."""
        spec = self.specs.get(runtime) or shipped_spec(runtime)
        return account_spec(spec) if spec else None

    def _adapter(self, runtime: str) -> LoginAdapter | None:
        spec = self.spec(runtime)
        return LOGIN_ADAPTERS.get(spec.login_check or "") if spec else None

    def _signed_in(self, runtime: str) -> str | None:
        """The account its login file names, in the daemon's own environment; None: no login to read."""
        if runtime not in self._readers:
            spec, adapter = self.spec(runtime), self._adapter(runtime)
            root = agent_home(spec, self.home, self.env) if spec else None
            if spec is None or adapter is None or root is None:
                self._readers[runtime] = lambda: None
            else:
                where = adapter.label_root(self.home, root, home_moved(spec, self.env)) if adapter.label_root else root
                self._readers[runtime] = adapter.label(where)
        return self._readers[runtime]()

    def _api_key(self, runtime: str) -> str | None:
        adapter = self._adapter(runtime)
        return API_KEY if adapter and any(self.env.get(name) for name in adapter.api_key_vars) else None

    def own(self, runtime: str) -> str | None:
        """The account a session of this runtime runs as, started in the daemon's own environment."""
        return self._signed_in(runtime) or self._api_key(runtime)

    def email(self, runtime: str) -> str | None:
        """The signed-in account, unless the environment overrides it (`auth_overrides`: an API key, …)."""
        spec = self.spec(runtime)
        if spec is None or any(self.env.get(name) for name in spec.auth_overrides):
            return None
        return self._signed_in(runtime)

    def login_label(self, runtime: str) -> str | None:
        return self.email(runtime) or self._api_key(runtime)

    def launch_env(self, runtime: str) -> dict[str, str | None]:
        """The variables that decide which login a launch of this runtime uses."""
        spec = self.spec(runtime)
        names = ("HOME", *([spec.account_home_env] if spec and spec.account_home_env else []))
        return {name: self.env.get(name) for name in (*names, *(spec.auth_overrides if spec else []))}

    def __call__(self, session: Session) -> str | None:
        return self.own(session.runtime)
