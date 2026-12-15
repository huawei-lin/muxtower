"""Local file hooks are separate from the authenticated HTTP harnesses."""

import json
import logging
import shlex
import sys
from pathlib import Path

from muxtower.hooks import agy_event
from muxtower.hooks.events import HookEvent
from muxtower.hooks.relay import write_private

TAG = "muxtower-agy-v1"
logger = logging.getLogger(__name__)


def configure(remove: bool) -> None:
    path = Path.home() / ".gemini/config/hooks.json"
    data = json.loads(path.read_text()) if path.exists() else {}
    if not isinstance(data, dict) or path.is_symlink():
        raise ValueError("unsupported hooks file")
    command = shlex.join([sys.executable, "-I", "-S", agy_event.__file__])
    handler = {"type": "command", "command": command}
    entry = {
        name: [{"matcher": ".*", "hooks": [handler]} if name.endswith("ToolUse") else handler]
        for name in agy_event.EVENTS
    }
    if TAG in data and data[TAG] != entry:
        raise ValueError("modified hook entry")
    if remove:
        if TAG not in data:
            return
        del data[TAG]
    else:
        data[TAG] = entry
    write_private(path, json.dumps(data, indent=2) + "\n")


FILE_HOOKS = {"agy-events": configure}


def read_events(path: Path, offset: int) -> tuple[int, list[HookEvent]]:
    events = []
    try:
        with path.open("rb") as stream:
            stream.seek(offset)
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                offset += len(line)
                try:
                    name = json.loads(line)["event"]
                except (ValueError, TypeError, KeyError):
                    continue
                if name in agy_event.EVENTS:
                    events.append(HookEvent(hook_event_name=name))
    except FileNotFoundError:
        return offset, events
    except OSError:
        logger.warning("Cannot read local hook events")
    return offset, events
