"""Where a runtime keeps its login and sessions (its home), from its spec: shared by session and
Default-only readers. Callers pass the spec of the runtime they serve."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from muxtower.runtimes.spec import RuntimeConfig


@dataclass(frozen=True)
class AgentHome:
    runtime: str
    root: Path

    def contains(self, path: str | Path) -> bool:
        return within(self.root, path)


def within(root: Path, path: str | Path) -> bool:
    """Whether `path`, its links followed, is inside `root` (a runtime's home): a file found there is its own."""
    try:
        return Path(path).resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError):
        return False


def runtime_home(spec: "RuntimeConfig", home: Path | None = None, env: Mapping[str, str] = os.environ) -> Path | None:
    """The runtime's home: its `account_home_env` variable's value where set, else `account_default_folder`
    under the user's home. None: its spec declares no home."""
    if not spec.account_home_env or not spec.account_default_folder:
        return None
    override = env.get(spec.account_home_env)
    return Path(override).expanduser() if override else (home or Path.home()) / spec.account_default_folder


def shipped_spec(name: str) -> "RuntimeConfig | None":
    """The shipped runtime of that name's spec; None: no shipped runtime has it."""
    return _shipped(name)


@lru_cache(maxsize=16)
def _shipped(name: str) -> "RuntimeConfig | None":
    from muxtower.runtimes.spec import builtin_spec

    if not name.replace("-", "").isalnum():
        return None
    try:
        return builtin_spec(name)
    except (OSError, ValueError):
        return None


def account_spec(spec: "RuntimeConfig") -> "RuntimeConfig":
    """The spec whose account fields say where the runtime's files are: its own, or, where an owner's copy
    turned accounts off (no home declared), the shipped one's of that name. The files stay where they are."""
    if spec.account_home_env and spec.account_default_folder:
        return spec
    return shipped_spec(spec.name) or spec


def agent_home(spec: "RuntimeConfig", home: Path | None = None, env: Mapping[str, str] = os.environ) -> Path | None:
    """Where the runtime's files are (its login, its sessions): `runtime_home`, else the shipped spec's
    where an owner's copy turned accounts off. `runtime_home` alone is the account home (None: accounts
    off), which account choices and launches go by."""
    return runtime_home(account_spec(spec), home, env)


def home_moved(spec: "RuntimeConfig", env: Mapping[str, str]) -> bool:
    """Its home variable is set: the runtime's home is not its default folder."""
    return bool(spec.account_home_env and env.get(spec.account_home_env))
