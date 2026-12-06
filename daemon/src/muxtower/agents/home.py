"""CLI home resolution shared by session and Default-only readers."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AgentHome:
    runtime: str
    root: Path

    def contains(self, path: str | Path) -> bool:
        try:
            return Path(path).resolve().is_relative_to(self.root.resolve())
        except (OSError, RuntimeError):
            return False


def default_root(variable: str, folder: str, home: Path, env: Mapping[str, str]) -> Path:
    override = env.get(variable)
    return Path(override).expanduser() if override else home / folder


def claude_home(home: Path | None = None, env: Mapping[str, str] = os.environ) -> Path:
    return default_root("CLAUDE_CONFIG_DIR", ".claude", home or Path.home(), env)


def codex_home(home: Path | None = None, env: Mapping[str, str] = os.environ) -> Path:
    return default_root("CODEX_HOME", ".codex", home or Path.home(), env)


def claude_metadata(home: Path, env: Mapping[str, str]) -> Path:
    return (claude_home(home, env) if env.get("CLAUDE_CONFIG_DIR") else home) / ".claude.json"
