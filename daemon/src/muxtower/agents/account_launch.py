"""Resolve a launch to the machine-local CLI login selected by the owner."""

import os
import shlex
import sys
import time
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path

from muxtower.agents.account_models import AccountBinding, AccountConfig, AccountInfo
from muxtower.agents.accounts import Accounts
from muxtower.agents.home import AgentHome, default_root
from muxtower.agents.logins.ports import LoginStatus
from muxtower.agents.logins.registry import LOGIN_ADAPTERS
from muxtower.errors import Conflict, ConflictCode, LoginConflict
from muxtower.runtimes.spec import RuntimeConfig

ACCOUNT_MARK = "MUXTOWER_ACCOUNT_BINDING"
_LOGIN_CODES = {
    LoginStatus.MISSING: ConflictCode.AGENT_LOGIN_MISSING,
    LoginStatus.EXPIRED: ConflictCode.AGENT_LOGIN_EXPIRED,
    LoginStatus.UNREADABLE: ConflictCode.AGENT_LOGIN_UNREADABLE,
}


class AccountLaunch:
    def __init__(
        self, entries: Sequence[AccountConfig], machine: str, home: Path, env: Mapping[str, str] = os.environ
    ) -> None:
        self.entries = {entry.id: entry for entry in entries}
        self.machine = machine
        self.home = home
        self.env = env
        self._metadata = lru_cache(maxsize=64)(self._account_metadata)

    def infos(self, runtimes: Mapping[str, RuntimeConfig]) -> list[AccountInfo]:
        infos = []
        for entry in self.entries.values():
            runtime = runtimes[entry.runtime]
            binding = self.resolve(runtime, entry.id, None)
            if binding is not None:
                infos.append(AccountInfo(id=binding.id, runtime=binding.runtime, label=binding.label))
        return infos

    def resolve(
        self, runtime: RuntimeConfig, account_id: str | None, saved: AccountBinding | None
    ) -> AccountBinding | None:
        if saved and account_id and account_id != saved.id:
            raise Conflict("the selected account differs from the saved account", code=ConflictCode.ACCOUNT_MISMATCH)
        account_id = saved.id if saved else account_id
        if account_id is None:
            return None
        entry = self.entries.get(account_id)
        if (
            not entry
            or entry.runtime != runtime.name
            or not runtime.account_home_env
            or not runtime.login_check
            or sys.platform in LOGIN_ADAPTERS[runtime.login_check].unsupported_platforms
            or (saved and (saved.runtime != entry.runtime or saved.root != entry.config_dir.resolve()))
        ):
            raise Conflict(
                f"account {account_id} is unavailable on {self.machine}. "
                f"Configured IDs for {runtime.name}: "
                f"{', '.join(e.id for e in self.entries.values() if e.runtime == runtime.name) or 'none'}.",
                code=ConflictCode.ACCOUNT_UNAVAILABLE,
            )
        label = self._label(runtime, entry)
        return AccountBinding(id=entry.id, runtime=entry.runtime, root=entry.config_dir, label=label)

    def _account_metadata(self, variable: str, root: Path) -> Accounts:
        return Accounts(self.home, {variable: str(root)})

    def _label(self, runtime: RuntimeConfig, entry: AccountConfig) -> str:
        if entry.label:
            return entry.label
        if runtime.account_home_env and runtime.login_check:
            metadata = self._metadata(runtime.account_home_env, entry.config_dir)
            if label := metadata.login_label(runtime.login_check):
                return label
        return entry.id

    def display(self, runtime: RuntimeConfig, binding: AccountBinding) -> str:
        entry = self.entries.get(binding.id)
        if entry and entry.runtime == binding.runtime and entry.config_dir == binding.root:
            return self._label(runtime, entry)
        return binding.label

    def home_for(self, runtime: RuntimeConfig, binding: AccountBinding | None) -> AgentHome | None:
        if binding is not None:
            return AgentHome(binding.runtime, binding.root)
        if not runtime.login_check or not runtime.account_home_env:
            return None
        folder = LOGIN_ADAPTERS[runtime.login_check].default_folder
        return AgentHome(runtime.name, default_root(runtime.account_home_env, folder, self.home, self.env))

    def check(self, runtime: RuntimeConfig, binding: AccountBinding | None) -> None:
        if not runtime.login_check or not runtime.account_home_env or not runtime.login_command:
            return
        adapter = LOGIN_ADAPTERS[runtime.login_check]
        override = self.env.get(runtime.account_home_env)
        if binding is None:
            if sys.platform in adapter.unsupported_platforms or adapter.default_auth_override(self.env):
                return  # legacy auth the file reader cannot establish
        home = self.home_for(runtime, binding)
        assert home is not None
        root = home.root
        status = adapter.check(root, time.time())
        code = _LOGIN_CODES.get(status)
        if code is None or (binding is None and status is LoginStatus.UNREADABLE):
            return
        # A missing default file can also mean an existing installation uses a CLI auth mechanism outside
        # the supported stores. Keep the legacy launch path until account configuration opts in.
        if (
            binding is None
            and status is LoginStatus.MISSING
            and not any(entry.runtime == runtime.name for entry in self.entries.values())
        ):
            return
        label = binding.label if binding else "Default"
        command = (
            runtime.login_command.replace("{root}", shlex.quote(str(root)))
            if binding or override
            else (
                runtime.login_command.partition(" ")[2]
                or runtime.login_command.replace("{root}", shlex.quote(str(root)))
            )
        )
        raise Conflict(
            f"{label} login is {status.value} on {self.machine}. Run `{command}` there.",
            code=code,
            login=LoginConflict(
                runtime=runtime.name,
                account_id=binding.id if binding else None,
                machine=self.machine,
                login_command=command,
            ),
        )

    @staticmethod
    def apply(runtime: RuntimeConfig, binding: AccountBinding, env: dict[str, str], argv: list[str]) -> list[str]:
        assert runtime.account_home_env and runtime.login_check
        env[runtime.account_home_env] = str(binding.root)
        env[ACCOUNT_MARK] = binding.model_dump_json()
        names = LOGIN_ADAPTERS[runtime.login_check].auth_overrides
        return ["env", *(arg for name in names for arg in ("-u", name)), *argv] if names else argv
