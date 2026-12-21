"""Local hook events and replay of validated transcript metadata from the HTTP harness."""

import json
import logging
import os
import shlex
import stat
import time
from pathlib import Path

from muxtower.agents.agy import transcript
from muxtower.hooks import agy_event, agy_settings
from muxtower.hooks.events import HookEvent
from muxtower.hooks.relay import write_private
from muxtower.updates import install

EVENT_COPY = "agy_event.py"
LINE_BYTES = 64 * 1024
TICK_BYTES = 4 * LINE_BYTES
TAG = "muxtower-agy-v1"
logger = logging.getLogger(__name__)


def _path() -> Path:
    return agy_settings.path_for("hooks.json")


def _entry(copy: Path) -> dict[str, object]:
    command = shlex.join([install.stable_python(), "-I", "-S", str(copy)])
    handler = {"type": "command", "command": command}
    return {
        name: [{"matcher": ".*", "hooks": [handler]} if name.endswith("ToolUse") else handler]
        for name in agy_event.EVENTS
    }


def installed_note() -> str:
    try:
        data = agy_settings.parse(agy_settings.read(_path()))
    except (OSError, ValueError):
        return ""
    if isinstance(data, dict) and TAG in data:
        return "agy: muxtower hook installed in ~/.gemini/config/hooks.json"
    return ""


def configure(remove: bool, state_dir: Path) -> None:
    path = _path()
    if remove and not path.parent.exists():
        return
    with agy_settings.locked(path, remove):
        _update(path, remove, state_dir)


def _update(path: Path, remove: bool, state_dir: Path) -> None:
    initial = original = agy_settings.read(path)
    data = agy_settings.parse(original)
    if not remove and agy_settings.HTTP_TAG in data:
        raise ValueError("remove the HTTP hook first")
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
            agy_settings.unchanged(path, initial)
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
    agy_settings.unchanged(path, initial)
    write_private(path, updated)


FILE_HOOKS = {"agy-events": configure}
HOOK_NOTES = {"agy-events": installed_note}


TRANSCRIPT = "Transcript"


class LocalReport(HookEvent):
    """Untrusted until the session and the harness have been authenticated."""

    harness: str
    hint: tuple[str, str] | None = None

    def remember(self, path: Path, previous: str | None) -> str | None:
        """Append only a changed public path to this launch's existing private event file."""
        if self.hint is None:
            return previous
        cid, reported = self.hint
        public = transcript(cid, reported)
        if not public or public == previous:
            return previous
        line = json.dumps(dict(event=TRANSCRIPT, conversationId=cid, transcriptPath=public)) + "\n"
        try:
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "ab", buffering=0) as stream:
                info = os.fstat(fd)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.getuid()
                    or info.st_mode & 0o077
                    or info.st_nlink != 1
                ):
                    return previous
                stream.write(line.encode())
        except OSError:
            logger.warning("Cannot save local transcript metadata")
            return previous
        return public


class FileEvent(HookEvent):
    # The file is replayed from the start on restart. Only its writer knows the original time.
    written: float | None = None


def read_events(path: Path, offset: int, *, metadata: bool = True) -> tuple[int, list[FileEvent]]:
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
                if name == TRANSCRIPT and metadata:
                    public = transcript(row.get("conversationId"), row.get("transcriptPath"))
                    events.append(FileEvent(hook_event_name=TRANSCRIPT, transcript_path=public))
                elif name in agy_event.EVENTS:
                    path_hint = transcript(row.get("conversationId"), row.get("transcriptPath"))
                    ts = row.get("ts")
                    written = ts if type(ts) in (int, float) and 0 < ts <= time.time() else None
                    events.append(FileEvent(hook_event_name=name, transcript_path=path_hint, written=written))
    except FileNotFoundError:
        return offset, events
    except OSError:
        logger.warning("Cannot read local hook events")
    return offset, events
