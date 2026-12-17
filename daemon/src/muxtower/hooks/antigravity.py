"""Antigravity CLI's hooks: command hooks registered under `~/.gemini/config/hooks.json` (`"muxtower"`
entry) that run `relay.py --env MUXTOWER_HOOK_TARGET --antigravity`.

Antigravity loads hooks from `~/.gemini/config/hooks.json` (or `.agents/hooks.json`), not from CLI flags.
So muxtower registers one conditional entry there, preserving all other user hooks, and passes the
session's private 0600 target file through `MUXTOWER_HOOK_TARGET` in the launched tmux pane's environment.
Ordinary `agy` sessions outside muxtower do not set that variable, so the relay returns pass-through JSON
immediately without posting anything."""

import json
import logging
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any

from muxtower.agents.antigravity import last_reply_in
from muxtower.hooks.events import AskingTools, HookEvent
from muxtower.hooks.mcp_bridge import MCP_URL_ENV, bridge_command
from muxtower.hooks.ports import MCP_SERVER, HookLaunch
from muxtower.hooks.relay import relay_env_command, write_target

logger = logging.getLogger("muxtower.hooks.antigravity")

HOOK_TARGET_ENV = "MUXTOWER_HOOK_TARGET"
HOOK_KEY = "muxtower"
TIMEOUT_SECONDS = 5

FLAT_EVENTS = ("SessionStart", "PreInvocation", "PostInvocation", "Stop")
MATCHER_EVENTS = ("PreToolUse", "PostToolUse")


def hook_entry(command: str) -> dict[str, Any]:
    """The `"muxtower"` hook entry in `~/.gemini/config/hooks.json`."""
    handler = {"type": "command", "command": command, "timeout": TIMEOUT_SECONDS}
    entry: dict[str, Any] = {event: [dict(handler)] for event in FLAT_EVENTS}
    for event in MATCHER_EVENTS:
        entry[event] = [{"matcher": "*", "hooks": [dict(handler)]}]
    return entry


def default_hooks_file() -> Path:
    return Path.home() / ".gemini" / "config" / "hooks.json"


def default_mcp_file() -> Path:
    return Path.home() / ".gemini" / "config" / "mcp_config.json"


def mcp_server_entry() -> dict[str, Any]:
    """The `"muxtower"` stdio bridge entry in `~/.gemini/config/mcp_config.json`."""
    command, args = bridge_command()
    return {"command": command, "args": args, "disabled": False}


def _write_json_atomic(path: Path, data: dict[str, Any]) -> None:
    """Write `data` to `path` via a unique temp file in the same directory so concurrent launches never race."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_path = tmp.name
            tmp.write(json.dumps(data, indent=2) + "\n")
        os.replace(tmp_path, path)
    except OSError:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def ensure_global_mcp(mcp_file: Path | None = None) -> Path | None:
    """Install or update only the `"muxtower"` server in Antigravity's global mcp_config.json.

    Preserves all other user MCP servers; leaves malformed non-empty JSON untouched."""
    path = mcp_file or default_mcp_file()
    desired = mcp_server_entry()
    existing: dict[str, Any] = {}
    if path.exists():
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            logger.warning("cannot read %s; leaving Antigravity MCP config untouched: %s", path, exc)
            return None
        if text.strip():
            try:
                loaded = json.loads(text)
            except ValueError as exc:
                logger.warning("cannot parse %s; leaving Antigravity MCP config untouched: %s", path, exc)
                return None
            if not isinstance(loaded, dict):
                logger.warning("unexpected JSON structure in %s; leaving Antigravity MCP config untouched", path)
                return None
            existing = loaded
    servers = existing.get("mcpServers")
    if servers is None:
        servers = {}
    elif not isinstance(servers, dict):
        logger.warning("unexpected mcpServers structure in %s; leaving Antigravity MCP config untouched", path)
        return None
    if servers.get(MCP_SERVER) == desired:
        return path
    updated = {**existing, "mcpServers": {**servers, MCP_SERVER: desired}}
    try:
        _write_json_atomic(path, updated)
    except OSError as exc:
        logger.warning("cannot write %s: %s", path, exc)
        return None
    return path


def ensure_global_hooks(command: str, hooks_file: Path | None = None) -> Path | None:
    """Install or update only the `"muxtower"` key in Antigravity's global hooks.json.

    Never overwrites other user hooks; if the file holds invalid JSON, logs and leaves it untouched."""
    path = hooks_file or default_hooks_file()
    desired = hook_entry(command)
    existing: dict[str, Any] = {}
    if path.exists():
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            logger.warning("cannot read %s; leaving Antigravity hooks untouched: %s", path, exc)
            return None
        if text.strip():
            try:
                loaded = json.loads(text)
            except ValueError as exc:
                logger.warning("cannot parse %s; leaving Antigravity hooks untouched: %s", path, exc)
                return None
            if not isinstance(loaded, dict):
                logger.warning("unexpected JSON structure in %s; leaving Antigravity hooks untouched", path)
                return None
            if loaded.get(HOOK_KEY) == desired:
                return path
            existing = loaded
    updated = {**existing, HOOK_KEY: desired}
    try:
        _write_json_atomic(path, updated)
    except OSError as exc:
        logger.warning("cannot write %s: %s", path, exc)
        return None
    return path


class AntigravityHooks:
    name = "antigravity"
    asking = AskingTools(questions=frozenset({"ask_question"}))
    guards: frozenset[str] = frozenset()
    guarded_settings: Mapping[str, object] = MappingProxyType({})

    def __init__(self, hooks_file: Path | None = None, mcp_file: Path | None = None) -> None:
        self._hooks_file = hooks_file
        self._mcp_file = mcp_file

    def _target_path(self, launch: HookLaunch) -> Path:
        return launch.files / f"{launch.session_id}.antigravity.json"

    def launch_args(self, launch: HookLaunch) -> list[str]:
        write_target(self._target_path(launch), launch.url, launch.session_id, launch.token)
        command = relay_env_command(HOOK_TARGET_ENV, antigravity=True)
        ensure_global_hooks(command, self._hooks_file)
        if launch.mcp_url:
            ensure_global_mcp(self._mcp_file)
        return []

    def launch_env(self, launch: HookLaunch) -> dict[str, str]:
        env = {HOOK_TARGET_ENV: str(self._target_path(launch))}
        if launch.mcp_url:
            env[MCP_URL_ENV] = launch.mcp_url
        return env

    def event(self, body: bytes) -> HookEvent:
        try:
            raw: Any = json.loads(body)
        except ValueError as exc:
            raise ValueError("not an Antigravity hook event") from exc
        if not isinstance(raw, dict):
            raise ValueError("not an Antigravity hook event")
        event_name = raw.get("hookEventName")
        if not isinstance(event_name, str) or not event_name:
            raise ValueError("not an Antigravity hook event")

        conv_id = raw.get("conversationId")
        root_id = raw.get("rootConversationId")
        if isinstance(conv_id, str) and isinstance(root_id, str) and root_id and conv_id != root_id:
            # Subagent lifecycle events must not mark the root session idle or replace its transcript.
            return HookEvent(hook_event_name="SubagentActivity")

        tp = raw.get("transcriptPath")
        transcript_path = os.path.expanduser(tp) if isinstance(tp, str) and tp else None
        cwd = raw.get("cwd") if isinstance(raw.get("cwd"), str) and raw.get("cwd") else None

        tool_name: str | None = None
        tool_input: Any = None
        tool_call = raw.get("toolCall")
        if isinstance(tool_call, dict):
            if isinstance(tool_call.get("name"), str):
                tool_name = tool_call["name"]
            tool_input = tool_call.get("args")

        message: str | None = None
        last_assistant_message: str | None = None
        if event_name == "Stop":
            reason = raw.get("terminationReason")
            if reason == "ERROR":
                event_name = "StopFailure"
                err = raw.get("error")
                message = err if isinstance(err, str) and err else "Antigravity execution error"
            elif reason == "USER_CANCELED":
                event_name = "Interrupt"
            elif raw.get("fullyIdle") is False:
                # Non-daemon background tasks or subagents are still running and will wake this session.
                event_name = "BackgroundWait"
            elif transcript_path:
                last_assistant_message = last_reply_in(transcript_path)

        return HookEvent.model_validate(
            {
                "hook_event_name": event_name,
                "tool_name": tool_name,
                "tool_input": tool_input,
                "message": message,
                "last_assistant_message": last_assistant_message,
                "transcript_path": transcript_path,
                "cwd": cwd,
            }
        )
