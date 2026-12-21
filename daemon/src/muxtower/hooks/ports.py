from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from muxtower.hooks.events import AskingTools, HookEvent


@dataclass(frozen=True)
class HookLaunch:
    """One session muxtower starts, as its hooks need to know it."""

    session_id: str
    token: str  # the session's hook token: hooks present it, the daemon keeps only its hash
    url: str  # where its events are received: <daemon>/v1/hooks/<harness>
    files: Path  # where a harness keeps the files it writes for the session (named after its id)
    mcp_url: str | None = None  # this daemon's MCP endpoint, for the session to reach as itself
    # The only tools it may use (names, or prefixes ending in "*"), enforced by the harness's guard (`guards`):
    # the concierge's. None: no guard.
    allowed_tools: tuple[str, ...] | None = None


SESSION_TOKEN_PREFIX = "session."  # noqa: S105 - a prefix, not a secret
MCP_SERVER = "muxtower"
MCP_TOKEN_ENV = "MUXTOWER_MCP_TOKEN"  # noqa: S105 - the variable's name
HOOK_TOKEN_ENV = "MUXTOWER_HOOK_TOKEN"  # noqa: S105 - the variable's name


def session_token(session_id: str, hook_token: str) -> str:
    return f"{SESSION_TOKEN_PREFIX}{session_id}.{hook_token}"


class HookHarness(Protocol):
    """An agent harness whose hooks muxtower wires up for the sessions it starts (a runtime's `hooks`).

    It says how its agent is told to report (`launch_args`, without touching the owner's own config),
    how to read what it reports (`event`, in Claude Code's vocabulary), and which tool calls are the
    agent asking the owner. Events arrive at `POST /v1/hooks/<name>` with the session's id and token."""

    name: str
    asking: AskingTools
    # The guards it can wire (`HookLaunch.allowed_tools`): "pre_tool_use", a hook that blocks a call before it
    # runs, whatever the agent's permission mode. A runtime whose harness has none cannot host the concierge.
    guards: frozenset[str]
    # What its agent's own settings add for a guarded session (the concierge), beside the guard: what else would
    # run a shell outside the tools the guard sees. Part of the concierge's launch stamp (`concierge/stamp.py`).
    guarded_settings: Mapping[str, object]

    def launch_args(self, launch: HookLaunch) -> list[str]:
        """Arguments for the agent's command line; may write files into `launch.files`. With
        `launch.mcp_url`, they also give it muxtower's MCP server, reached with the token in its environment
        (`MCP_TOKEN_ENV`: never in a file or an argv)."""
        ...

    def event(self, body: bytes) -> HookEvent:
        """Raises ValueError for a body that is not one of its events."""
        ...


@runtime_checkable
class LaunchEnvironment(Protocol):
    """An opt-in harness supplying its own private environment, including any tokens it needs."""

    def launch_env(self, launch: HookLaunch) -> dict[str, str]: ...
