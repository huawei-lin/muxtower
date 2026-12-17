"""Claude Code's hooks: a `--settings` file whose command hooks run `relay.py` for every event, which posts
it to the daemon. Not http hooks: Claude Code tells the agent about each one that fails ("PostToolUse:Bash
hook error … ECONNREFUSED" while the daemon restarts), and the agent took muxtower for gone; the relay tries
again and otherwise says nothing. Nothing is written to the user's own settings.json."""

import json
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from pydantic import ValidationError

from muxtower.hooks.events import AskingTools, HookEvent
from muxtower.hooks.guard import guard_command, install_guard
from muxtower.hooks.guard_file import guard_file, guard_text
from muxtower.hooks.ports import MCP_SERVER, MCP_TOKEN_ENV, HookLaunch
from muxtower.hooks.relay import relay_command, write_private, write_target

EVENTS = [
    "SessionStart",
    "SessionEnd",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "PostToolUseFailure",
    "PermissionRequest",
    "PermissionDenied",
    "Notification",
    "Stop",
    "StopFailure",
]


# A guarded session's (the concierge's) settings beside its guard. `disableSkillShellExecution`: a skill's or custom
# command's inline shell (!`…` and ```! blocks) is replaced by "[shell command execution disabled by policy]"
# instead of run; it runs before any tool call, so the guard never sees it (settings-reference; checked by behaviour
# on Claude Code 2.1.346 in print mode, with Bash allowed: off, a project command's and skill's inline shell ran; on,
# neither did). Bundled skills and managed settings' are unaffected, as is the owner's "!" at its prompt. This
# `--settings` file outranks the user, project and local settings files (only managed policy is above it: settings
# docs, "Settings precedence"), so a `disableSkillShellExecution: false` in one of them cannot undo it; the
# concierge's `--restricted` does not even load them, and its runtime reserves `--setting-sources` and `--settings`
# (`reserved_args`), so the owner's `concierge.args` cannot bring them back. The hooks are written after these
# settings: a "hooks" key among them never replaces the guard.
GUARDED_SETTINGS: Mapping[str, object] = MappingProxyType({"disableSkillShellExecution": True})


def hook_settings(
    command: str, guard: str | None = None, guarded: Mapping[str, object] = GUARDED_SETTINGS
) -> dict[str, Any]:
    """Every event to the relay; with `guard`, PreToolUse first to the guard, for every tool (no matcher), and
    `guarded` settings beside the hooks (which they never replace)."""
    hook = {"type": "command", "command": command, "timeout": 5}
    events: dict[str, list[dict[str, Any]]] = {event: [{"hooks": [hook]}] for event in EVENTS}
    if guard is not None:
        # onFailure: a guard that fails or times out blocks the call too (else the call goes on: hooks.md, "Block
        # the action when a hook fails"; Claude Code 2.1.295 and later).
        blocking = {"type": "command", "command": guard, "timeout": 10, "onFailure": "block"}
        events["PreToolUse"].insert(0, {"hooks": [blocking]})
        return {**guarded, "hooks": events}
    return {"hooks": events}


class ClaudeCodeHooks:
    name = "claude-code"
    asking = AskingTools(questions=frozenset({"AskUserQuestion"}), plans=frozenset({"ExitPlanMode"}))
    guards = frozenset({"pre_tool_use"})  # `guard.py`: blocks by exit code 2, before any permission check
    guarded_settings = GUARDED_SETTINGS

    def launch_args(self, launch: HookLaunch) -> list[str]:
        settings = launch.files / f"{launch.session_id}.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        target = write_target(
            launch.files / f"{launch.session_id}.relay.json", launch.url, launch.session_id, launch.token
        )
        guard = None
        if launch.allowed_tools is not None:
            install_guard(launch.files)
            allowed = write_private(guard_file(launch.files, launch.session_id), guard_text(launch.allowed_tools))
            guard = guard_command(allowed)
        settings.write_text(json.dumps(hook_settings(relay_command(target), guard, self.guarded_settings)))
        args = ["--settings", str(settings)]
        if launch.mcp_url:
            # No token in the file: Claude Code expands `${VAR}` in an --mcp-config server's headers, and the
            # token is in the environment muxtower starts it with (its launch file, `sessions/launch_files.py`).
            # ${VAR} expansion in --mcp-config headers: verified by behaviour on Claude Code 2.1.346,
            # undocumented; re-check when the version moves. Should it stop, `/v1/mcp` answers 401 and logs
            # it once (`mcp/routes.py` UNEXPANDED).
            bearer = {"Authorization": f"Bearer ${{{MCP_TOKEN_ENV}}}"}
            server = {"type": "http", "url": launch.mcp_url, "headers": bearer}
            config = write_private(
                launch.files / f"{launch.session_id}.mcp.json", json.dumps({"mcpServers": {MCP_SERVER: server}})
            )
            # `=`: the option takes several values, and would take a first prompt after it too.
            args += [f"--mcp-config={config}"]
        return args

    def launch_env(self, launch: HookLaunch) -> dict[str, str]:
        return {}

    def event(self, body: bytes) -> HookEvent:
        try:
            return HookEvent.model_validate_json(body)
        except ValidationError as exc:
            raise ValueError("not a Claude Code hook event") from exc
