"""Validate account config against the runtime registry on the local machine."""

import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from muxtower.agents.account_models import AccountConfig
from muxtower.agents.logins.registry import LOGIN_ADAPTERS
from muxtower.runtimes.spec import Runtime


def validate_accounts(
    accounts: Sequence[AccountConfig],
    runtimes: Mapping[str, Runtime],
    home: Path,
    env: Mapping[str, str] = os.environ,
    platform: str = sys.platform,
) -> None:
    roots: set[tuple[str, Path]] = set()
    for account in accounts:
        runtime = runtimes.get(account.runtime)
        spec = runtime.config if runtime else None
        if spec is None or not spec.account_home_env or not spec.login_check:
            raise ValueError(f"runtime {account.runtime} does not support accounts")
        adapter = LOGIN_ADAPTERS[spec.login_check]
        if platform in adapter.unsupported_platforms:
            raise ValueError(f"runtime {account.runtime} does not support explicit accounts on {platform}")
        override = env.get(spec.account_home_env)
        default = Path(override).expanduser() if override else home / adapter.default_folder
        key = (account.runtime, account.config_dir)
        if account.config_dir == default.resolve() or key in roots:
            raise ValueError(f"account {account.id} shares a login folder")
        roots.add(key)
