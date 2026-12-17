"""Local file hooks are separate from the authenticated HTTP harnesses."""

import json
import logging
import shlex
import time
from pathlib import Path

from muxtower.agents.agy import transcript
from muxtower.hooks import agy_event
from muxtower.hooks.events import HookEvent
from muxtower.hooks.relay import write_private
from muxtower.updates import install

EVENT_COPY = "agy_event.py"
LINE_BYTES = 64 * 1024
TICK_BYTES = 4 * LINE_BYTES
TAG = "muxtower-agy-v1"
logger = logging.getLogger(__name__)


def _path() -> Path:
    return Path.home() / ".gemini/config/hooks.json"


def _entry(copy: Path) -> dict[str, object]:
    command = shlex.join([install.stable_python(), "-I", "-S", str(copy)])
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
    if isinstance(data, dict) and TAG in data:
        return "agy: muxtower hook installed in ~/.gemini/config/hooks.json"
    return ""


def configure(remove: bool, state_dir: Path) -> None:
    path = _path()
    if path.is_symlink():
        raise ValueError("unsupported hooks file")
    original = path.read_bytes().decode() if path.exists() else None
    data = json.loads(original) if original is not None else {}
    if not isinstance(data, dict):
        raise ValueError("unsupported hooks file")
    copy = state_dir.absolute() / "hooks" / EVENT_COPY
    # Remove our previous definition first, preserving whitespace when we appended it.
    if TAG in data and original is not None:
        old = json.dumps(TAG) + ": " + json.dumps(data.pop(TAG))
        if original == "{" + old + "}\n":
            original = None
        else:
            suffix = ("," if data else "") + "\n  " + old + "\n"
            before, _, after = original.rpartition("}")
            original = (
                before.removesuffix(suffix) + "}" + after
                if before.endswith(suffix)
                else json.dumps(data, indent=2) + "\n"
            )
    elif remove:
        return

    if remove:
        if original is None:
            path.unlink()
            return
        updated = original
    else:
        data[TAG] = _entry(copy)
        pair = json.dumps(TAG) + ": " + json.dumps(data[TAG])
        if original is None:
            updated = "{" + pair + "}\n"
        else:
            before, _, after = original.rpartition("}")
            updated = before + ("," if len(data) > 1 else "") + "\n  " + pair + "\n}" + after
    if json.loads(updated) != data:
        raise ValueError("unexpected change to hooks file")
    if not remove:
        write_private(copy, Path(agy_event.__file__).read_text(encoding="utf-8"))
    write_private(path, updated)


FILE_HOOKS = {"agy-events": configure}
HOOK_NOTES = {"agy-events": installed_note}


class FileEvent(HookEvent):
    # The file is replayed from the start on restart. Only its writer knows the original time.
    written: float | None = None


def read_events(path: Path, offset: int) -> tuple[int, list[FileEvent]]:
    events = []
    try:
        with path.open("rb") as stream:
            # An offset inside a line means we exceeded the line limit on a previous tick.
            stream.seek(max(0, offset - 1))
            skipping = bool(offset and stream.read(1) != b"\n")
            remaining = TICK_BYTES - int(offset > 0)
            while remaining >= LINE_BYTES:
                line = stream.readline(LINE_BYTES)
                remaining -= len(line)
                if not line.endswith(b"\n"):
                    if len(line) < LINE_BYTES and not skipping:
                        break  # partial write, retry from its beginning
                    offset += len(line)
                    skipping = True
                    if not line:
                        break
                    continue
                offset += len(line)
                if skipping:
                    skipping = False
                    continue
                try:
                    row = json.loads(line)
                    name = row["event"]
                except (ValueError, TypeError, KeyError, RecursionError):
                    continue
                if name in agy_event.EVENTS:
                    path_hint = transcript(row.get("conversationId"), row.get("transcriptPath"))
                    ts = row.get("ts")
                    written = ts if type(ts) in (int, float) and 0 < ts <= time.time() else None
                    events.append(FileEvent(hook_event_name=name, transcript_path=path_hint, written=written))
    except FileNotFoundError:
        return offset, events
    except OSError:
        logger.warning("Cannot read local hook events")
    return offset, events
