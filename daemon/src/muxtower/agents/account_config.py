"""Validate account config against the runtime registry on the local machine."""

import logging
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from muxtower.agents.account_models import AccountConfig
from muxtower.agents.home import default_root
from muxtower.agents.logins.registry import LOGIN_ADAPTERS
from muxtower.runtimes.spec import Runtime

logger = logging.getLogger("muxtower.accounts")


def valid_accounts(
    accounts: Sequence[AccountConfig],
    runtimes: Mapping[str, Runtime],
    home: Path,
    env: Mapping[str, str] = os.environ,
    platform: str = sys.platform,
) -> list[AccountConfig]:
    valid: list[AccountConfig] = []
    ids: set[str] = set()
    roots: set[tuple[str, Path]] = set()
    for account in accounts:
        runtime = runtimes.get(account.runtime)
        spec = runtime.config if runtime else None
        if spec is None or not spec.account_home_env or not spec.login_check:
            logger.warning("ignoring account %s: runtime does not support accounts", account.id)
            continue
        if platform in LOGIN_ADAPTERS[spec.login_check].unsupported_platforms:
            logger.warning(
                "ignoring account %s: explicit accounts for this runtime are unsupported on %s", account.id, platform
            )
            continue
        if account.id in ids:
            logger.warning("ignoring account %s: duplicate account ID", account.id)
            continue
        try:
            default = default_root(spec, home, env)
            shares_default = default is not None and account.config_dir == default.resolve()
            is_file = account.config_dir.exists() and not account.config_dir.is_dir()
        except (OSError, RuntimeError):
            logger.warning("ignoring account %s: cannot resolve login folder", account.id)
            continue
        key = (account.runtime, account.config_dir)
        if is_file or shares_default or key in roots:
            reason = "login folder is not a directory" if is_file else "shares a login folder"
            logger.warning("ignoring account %s: %s", account.id, reason)
            continue
        ids.add(account.id)
        roots.add(key)
        valid.append(account)
    return valid
