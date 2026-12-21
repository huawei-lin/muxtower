"""Explicit opt-ins. Each invocation touches only the selected agy configuration."""

import json
import shlex
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any, Literal

from muxtower.hooks import agy_event
from muxtower.hooks import agy_settings as settings
from muxtower.hooks.file_events import FILE_HOOKS, TAG
from muxtower.hooks.ports import MCP_SERVER
from muxtower.hooks.relay import write_private
from muxtower.updates.install import stable_python

Mode = Literal["hook", "mcp"]
BRIDGE = Path(__file__).with_name("agy_bridge.py")


def _entry(copy: Path, mode: Mode) -> dict[str, Any]:
    command = stable_python()
    args = ["-I", "-S", str(copy), mode]
    if mode == "mcp":
        return {"command": command, "args": args, "disabled": False}
    handler = {"type": "command", "command": shlex.join([command, *args]), "timeout": 5}
    return {
        event: [{"matcher": ".*", "hooks": [handler]} if event.endswith("ToolUse") else handler]
        for event in agy_event.EVENTS
    }


def _path(mode: Mode) -> Path:
    return settings.path_for("hooks.json" if mode == "hook" else "mcp_config.json")


def _slot(data: dict[str, Any], mode: Mode) -> tuple[dict[str, Any], str]:
    if mode == "hook":
        return data, settings.HTTP_TAG
    servers = data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError("unsupported MCP configuration")
    return servers, MCP_SERVER


def _matches(value: object, expected: object) -> bool:
    # JSON false and 0 compare equal in Python.
    return json.dumps(value, sort_keys=True) == json.dumps(expected, sort_keys=True)


def enabled(state_dir: Path, mode: Mode) -> bool:
    """Only this installation may supply session credentials. Never edit settings at launch."""
    copy = state_dir.absolute() / "hooks" / BRIDGE.name
    try:
        if not copy.is_file() or copy.is_symlink():
            return False
        data = settings.parse(settings.read(_path(mode)))
        slot, key = _slot(data, mode)
        if key not in slot or (mode == "hook" and TAG in data):
            return False
        return _matches(slot[key], _entry(copy, mode)) and settings.read(copy) == BRIDGE.read_text(encoding="utf-8")
    except (OSError, ValueError, RecursionError):
        return False


def configure(mode: Mode, remove: bool, state_dir: Path) -> None:
    path = _path(mode)
    if remove and not path.parent.exists():
        return
    with settings.locked(path, remove):
        original = settings.read(path)
        data = settings.parse(original)
        slot, key = _slot(data, mode)
        copy = state_dir.absolute() / "hooks" / BRIDGE.name
        entry = _entry(copy, mode)
        if key in slot and not _matches(slot[key], entry):
            raise ValueError("entry belongs to another installation or has changed")
        if remove:
            if key not in slot:
                return
            del slot[key]  # Leave the helper for sessions which have already loaded its command.
        else:
            if mode == "hook" and TAG in data:
                raise ValueError("remove the file hook first")
            slot[key] = entry
        updated = json.dumps(data, indent=2) + "\n"
        if len(updated.encode()) > settings.LIMIT or settings.parse(updated) != data:
            raise ValueError("unsupported configuration")
        if not remove:
            write_private(copy, BRIDGE.read_text(encoding="utf-8"))
        settings.unchanged(path, original)
        if updated != original:
            write_private(path, updated)


LOCAL_HOOKS: dict[str, Callable[[bool, Path], None]] = {
    **FILE_HOOKS,
    "agy-http": partial(configure, "hook"),
    "agy-mcp": partial(configure, "mcp"),
}
