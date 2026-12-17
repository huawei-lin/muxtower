"""Account-scoped process and conversation readers."""

import os
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

from muxtower.agents.account_launch import AccountLaunch
from muxtower.agents.account_models import AccountBinding
from muxtower.agents.home import AgentHome
from muxtower.agents.logins.ports import ScopedProcesses
from muxtower.agents.logins.registry import LOGIN_ADAPTERS
from muxtower.infra.procfs import Children, family
from muxtower.runtimes.spec import RuntimeConfig
from muxtower.sessions.ports import ClaudeProcessPort


class AccountReaders:
    def __init__(
        self, accounts: AccountLaunch, runtimes: Mapping[str, RuntimeConfig], proc: Path = Path("/proc")
    ) -> None:
        self.accounts = accounts
        self.runtimes = runtimes
        self.proc = proc
        self.scoped = lru_cache(maxsize=64)(self._scoped)

    def _scoped(self, runtime: str, root: Path) -> ScopedProcesses | None:
        spec = self.runtimes.get(runtime)
        if spec is None or not spec.login_check:
            return None
        return LOGIN_ADAPTERS[spec.login_check].processes(root, self.proc, spec.binary)

    def processes(self, home: AgentHome) -> ClaudeProcessPort | None:
        reader = self.scoped(home.runtime, home.root)
        return reader.panes if reader else None

    def transcript(self, home: AgentHome, agent_id: str) -> str | None:
        reader = self.scoped(home.runtime, home.root)
        path = reader.transcript(agent_id) if reader else None
        return path if path and home.contains(path) and Path(path).is_file() else None

    def adopted(self, runtime: RuntimeConfig, pid: int) -> tuple[AgentHome | None, AccountBinding | None]:
        """Use the pane's own home when it discloses one. Auth environment is never returned."""
        if not runtime.account_home_env:
            return None, None
        expected = self.accounts.home_for(runtime, None)
        if expected is None:
            return None, None
        prefix = os.fsencode(runtime.account_home_env) + b"="
        for child in family(pid, Children(self.proc), 3):
            try:
                data = (self.proc / str(child) / "environ").read_bytes()
            except OSError:
                continue
            raw = next((v[len(prefix) :] for v in data.split(b"\0") if v.startswith(prefix)), None)
            if not raw:
                continue
            root = Path(os.fsdecode(raw))
            if not root.is_absolute():
                return AgentHome(runtime.name, root), None
            root = root.resolve()
            if root == expected.root.resolve():
                continue
            home = AgentHome(runtime.name, root)
            entry = next(
                (e for e in self.accounts.entries.values() if e.runtime == runtime.name and e.config_dir == root), None
            )
            return home, self.accounts.resolve(runtime, entry.id, None) if entry else None
        return None, None
