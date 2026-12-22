"""Shipped side question adapters. A CLI release that does not know one of the confining switches refuses to run."""

from collections.abc import Callable
from dataclasses import dataclass

DISABLED = (
    "hooks",
    "apps",
    "plugins",
    "shell_snapshot",
    "skill_mcp_dependency_install",
    "view_image",
    "goals",
    "image_generation",
    "computer_use",
    "browser_use",
    "shell_tool",
    "multi_agent",
)


@dataclass(frozen=True)
class ForkAdapter:
    arguments: Callable[[str | None, str], list[str]]
    launcher_needs: tuple[str, ...] = ()  # programs an install of the CLI may be a script for


def _codex_exec(parent: str | None, output: str) -> list[str]:
    args = ["exec", "-s", "read-only"]
    if parent:
        args.extend(["fork", parent])
    args.extend(
        [
            "--ephemeral",
            "--skip-git-repo-check",
            "--ignore-user-config",
            "--ignore-rules",
            "-c",
            'approval_policy="never"',
            "-c",
            'web_search="disabled"',
        ]
    )
    for feature in DISABLED:
        args.extend(["--disable", feature])
    return [*args, "-o", output, "-"]


ADAPTERS = {"codex-exec": ForkAdapter(_codex_exec, ("node",))}
