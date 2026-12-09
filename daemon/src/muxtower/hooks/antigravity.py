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
from pathlib import Path
from typing import Any

from muxtower.hooks.events import AskingTools, HookEvent
from muxtower.hooks.ports import HookLaunch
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


def ensure_global_hooks(command: str, hooks_file: Path | None = None) -> Path | None:
    """Install or update only the `"muxtower"` key in Antigravity's global hooks.json.

    Never overwrites other user hooks; if the file holds invalid JSON, logs and leaves it untouched."""
    path = hooks_file or default_hooks_file()
    desired = hook_entry(command)
    existing: dict[str, Any] = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("cannot read %s; leaving Antigravity hooks untouched: %s", path, exc)
            return None
        if not isinstance(loaded, dict):
            logger.warning("unexpected JSON structure in %s; leaving Antigravity hooks untouched", path)
            return None
        if loaded.get(HOOK_KEY) == desired:
            return path
        existing = loaded
    updated = {**existing, HOOK_KEY: desired}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(updated, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        logger.warning("cannot write %s: %s", path, exc)
        return None
    return path


class AntigravityHooks:
    name = "antigravity"
    asking = AskingTools(questions=frozenset({"ask_question"}))

    def __init__(self, hooks_file: Path | None = None) -> None:
        self._hooks_file = hooks_file

    def _target_path(self, launch: HookLaunch) -> Path:
        return launch.files / f"{launch.session_id}.antigravity.json"

    def launch_args(self, launch: HookLaunch) -> list[str]:
        write_target(self._target_path(launch), launch.url, launch.session_id, launch.token)
        command = relay_env_command(HOOK_TARGET_ENV, antigravity=True)
        ensure_global_hooks(command, self._hooks_file)
        return []

    def launch_env(self, launch: HookLaunch) -> dict[str, str]:
        return {HOOK_TARGET_ENV: str(self._target_path(launch))}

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
        if event_name == "Stop":
            reason = raw.get("terminationReason")
            if reason == "ERROR":
                event_name = "StopFailure"
                err = raw.get("error")
                message = err if isinstance(err, str) and err else "Antigravity execution error"
            elif reason == "USER_CANCELED":
                event_name = "Interrupt"

        return HookEvent.model_validate(
            {
                "hook_event_name": event_name,
                "tool_name": tool_name,
                "tool_input": tool_input,
                "message": message,
                "transcript_path": transcript_path,
                "cwd": cwd,
            }
        )
