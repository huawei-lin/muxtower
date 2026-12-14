"""Claude Code's hooks: a `--settings` file whose command hooks run `relay.py` for every event, which posts
it to the daemon. Not http hooks: Claude Code tells the agent about each one that fails ("PostToolUse:Bash
hook error … ECONNREFUSED" while the daemon restarts), and the agent took muxtower for gone; the relay tries
again and otherwise says nothing. Nothing is written to the user's own settings.json."""

import json
from typing import Any

from pydantic import ValidationError

from muxtower.hooks.events import AskingTools, HookEvent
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


def hook_settings(command: str) -> dict[str, Any]:
    hook = {"type": "command", "command": command, "timeout": 5}
    return {"hooks": {event: [{"hooks": [hook]}] for event in EVENTS}}


class ClaudeCodeHooks:
    name = "claude-code"
    asking = AskingTools(questions=frozenset({"AskUserQuestion"}), plans=frozenset({"ExitPlanMode"}))

    def launch_args(self, launch: HookLaunch) -> list[str]:
        settings = launch.files / f"{launch.session_id}.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        target = write_target(
            launch.files / f"{launch.session_id}.relay.json", launch.url, launch.session_id, launch.token
        )
        settings.write_text(json.dumps(hook_settings(relay_command(target))))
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

    def event(self, body: bytes) -> HookEvent:
        try:
            return HookEvent.model_validate_json(body)
        except ValidationError as exc:
            raise ValueError("not a Claude Code hook event") from exc
