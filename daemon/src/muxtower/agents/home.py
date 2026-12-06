"""CLI home resolution shared by session and Default-only readers."""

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


def default_root(spec: "RuntimeConfig", home: Path, env: Mapping[str, str]) -> Path | None:
    if not spec.account_home_env or not spec.account_default_folder:
        return None
    override = env.get(spec.account_home_env)
    return Path(override).expanduser() if override else home / spec.account_default_folder


def _runtime_home(name: str, home: Path | None, env: Mapping[str, str], spec: "RuntimeConfig | None") -> Path:
    from muxtower.runtimes.spec import builtin_spec

    base = home or Path.home()
    root = default_root(spec or builtin_spec(name), base, env) or default_root(builtin_spec(name), base, env)
    assert root is not None
    return root


def claude_home(
    home: Path | None = None, env: Mapping[str, str] = os.environ, spec: "RuntimeConfig | None" = None
) -> Path:
    return _runtime_home("claude-code", home, env, spec)


def codex_home(
    home: Path | None = None, env: Mapping[str, str] = os.environ, spec: "RuntimeConfig | None" = None
) -> Path:
    return _runtime_home("codex", home, env, spec)


def claude_metadata(home: Path, env: Mapping[str, str], spec: "RuntimeConfig | None" = None) -> Path:
    from muxtower.runtimes.spec import builtin_spec

    variable = (spec or builtin_spec("claude-code")).account_home_env or builtin_spec("claude-code").account_home_env
    return (claude_home(home, env, spec) if variable and env.get(variable) else home) / ".claude.json"
