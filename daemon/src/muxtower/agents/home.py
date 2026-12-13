"""Where a runtime keeps its login and sessions (its home), from its spec: shared by session and
Default-only readers. Callers pass the spec of the runtime they serve."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from muxtower.runtimes.spec import RuntimeConfig


@dataclass(frozen=True)
class AgentHome:
    runtime: str
    root: Path

    def contains(self, path: str | Path) -> bool:
        try:
            return Path(path).resolve().is_relative_to(self.root.resolve())
        except (OSError, RuntimeError):
            return False


def runtime_home(spec: "RuntimeConfig", home: Path | None = None, env: Mapping[str, str] = os.environ) -> Path | None:
    """The runtime's home: its `account_home_env` variable's value where set, else `account_default_folder`
    under the user's home. None: its spec declares no home."""
    if not spec.account_home_env or not spec.account_default_folder:
        return None
    override = env.get(spec.account_home_env)
    return Path(override).expanduser() if override else (home or Path.home()) / spec.account_default_folder


def home_moved(spec: "RuntimeConfig", env: Mapping[str, str]) -> bool:
    """Its home variable is set: the runtime's home is not its default folder."""
    return bool(spec.account_home_env and env.get(spec.account_home_env))
