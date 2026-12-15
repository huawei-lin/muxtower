"""Local file hooks are separate from the authenticated HTTP harnesses."""

import json
import logging
import shlex
import sys
from pathlib import Path

from muxtower.agents.agy import transcript
from muxtower.hooks import agy_event
from muxtower.hooks.events import HookEvent
from muxtower.hooks.relay import write_private

TAG = "muxtower-agy-v1"
logger = logging.getLogger(__name__)


def _path() -> Path:
    return Path.home() / ".gemini/config/hooks.json"


def _entry() -> dict[str, object]:
    command = shlex.join([sys.executable, "-I", "-S", agy_event.__file__])
    handler = {"type": "command", "command": command}
    return {
        name: [{"matcher": ".*", "hooks": [handler]} if name.endswith("ToolUse") else handler]
        for name in agy_event.EVENTS
    }


def installed_note() -> str:
    try:
        data = json.loads(_path().read_bytes())
    except (OSError, ValueError):
        return ""
    if isinstance(data, dict) and data.get(TAG) == _entry():
        return "agy: muxtower hook installed in ~/.gemini/config/hooks.json"
    return ""


def configure(remove: bool) -> None:
    path = _path()
    if path.is_symlink():
        raise ValueError("unsupported hooks file")
    original = path.read_bytes().decode() if path.exists() else None
    data = json.loads(original) if original is not None else {}
    if not isinstance(data, dict):
        raise ValueError("unsupported hooks file")
    entry = _entry()
    if TAG in data and data[TAG] != entry:
        raise ValueError("modified hook entry")
    # Append before the closing brace, preserving every byte of existing hook definitions.
    pair = json.dumps(TAG) + ": " + json.dumps(entry)
    standalone = "{" + pair + "}\n"
    if remove:
        if TAG not in data or original is None:
            return
        if original == standalone:
            path.unlink()
            return
        del data[TAG]
        suffix = ("," if data else "") + "\n  " + pair + "\n"
        before, _, after = original.rpartition("}")
        updated = (
            before.removesuffix(suffix) + "}" + after if before.endswith(suffix) else json.dumps(data, indent=2) + "\n"
        )
    elif TAG in data:
        return
    elif original is None:
        updated = standalone
    else:
        before, _, after = original.rpartition("}")
        updated = before + ("," if data else "") + "\n  " + pair + "\n}" + after
    write_private(path, updated)


FILE_HOOKS = {"agy-events": configure}
HOOK_NOTES = {"agy-events": installed_note}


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
                    row = json.loads(line)
                    name = row["event"]
                except (ValueError, TypeError, KeyError):
                    continue
                if name in agy_event.EVENTS:
                    path_hint = transcript(row.get("conversationId"), row.get("transcriptPath"))
                    events.append(HookEvent(hook_event_name=name, transcript_path=path_hint))
    except FileNotFoundError:
        return offset, events
    except OSError:
        logger.warning("Cannot read local hook events")
    return offset, events
