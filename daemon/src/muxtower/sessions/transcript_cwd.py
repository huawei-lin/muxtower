"""Where an agent works now, from its transcript: the folder its latest entry was written in.

Claude Code writes the folder of that moment into every transcript line (`cwd`), so it follows a `cd`; a
Codex rollout writes its thread's folder at each turn (`turn_context`, and `session_meta` first) under
`payload.cwd`. A transcript only grows, so each is read once per version (its mtime and size): its end
when first asked (further back, a step at a time, until a line names a folder), then only what was
appended since. A file that shrank or was replaced is read again from its end."""

import json
import os
import re
import shlex
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FIRST_READS = (65_536, 1_048_576, 4_194_304)  # how far back the first look goes, one step at a time
CODEX_ENTRIES = ("turn_context", "session_meta")
_CMD_SPLIT = re.compile(r"\s*(?:&&|\|\||;|\n)\s*")


def _decode_arg(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _cd_target(command: str, base_dir: str | None) -> str | None:
    """Resolve a leading `cd <dir>` in a shell command line; returns None when there is no `cd`."""
    head = _CMD_SPLIT.split(command.strip(), maxsplit=1)[0].strip()
    if not head:
        return None
    try:
        tokens = shlex.split(head)
    except ValueError:
        tokens = head.split()
    if not tokens or tokens[0] != "cd":
        return None
    idx = 1
    while idx < len(tokens) and tokens[idx] in ("-L", "-P", "--"):
        idx += 1
    if idx >= len(tokens):
        return None
    dest = tokens[idx]
    if dest == "-" or any(ch in dest for ch in ("$", "`", "*", "?")):
        return None
    if dest == "~" or dest.startswith("~/"):
        dest = os.path.expanduser(dest)
    elif not dest.startswith("/"):
        if not base_dir or not base_dir.startswith("/"):
            return None
        dest = os.path.join(base_dir, dest)
    return os.path.normpath(dest) if dest.startswith("/") else None


def _antigravity_cwd(entry: dict[str, Any], base_dir: str | None) -> str | None:
    if entry.get("type") != "PLANNER_RESPONSE":
        return None
    tool_calls = entry.get("tool_calls")
    if not isinstance(tool_calls, list):
        return None
    for call in reversed(tool_calls):
        if not isinstance(call, dict):
            continue
        args = call.get("args")
        if not isinstance(args, dict):
            continue
        for key in ("Cwd", "cwd"):
            raw = _decode_arg(args.get(key))
            if isinstance(raw, str) and raw.startswith("/"):
                return os.path.normpath(raw)
        if call.get("name") == "run_command":
            cmd = _decode_arg(args.get("CommandLine"))
            if isinstance(cmd, str):
                target = _cd_target(cmd, base_dir)
                if target:
                    return target
                if base_dir and base_dir.startswith("/"):
                    return os.path.normpath(base_dir)
    return None


def cwd_of(entry: Any, base_dir: str | None = None) -> str | None:
    """The folder one transcript line was written in, when it says one."""
    if not isinstance(entry, dict):
        return None
    cwd = entry.get("cwd")
    if cwd is None and entry.get("type") in CODEX_ENTRIES and isinstance(payload := entry.get("payload"), dict):
        cwd = payload.get("cwd")
    if cwd is None:
        cwd = _antigravity_cwd(entry, base_dir)
    return cwd if isinstance(cwd, str) and cwd.startswith("/") else None


def last_cwd_in(lines: list[bytes], base_dir: str | None = None) -> str | None:
    for line in reversed(lines):
        try:
            found = cwd_of(json.loads(line), base_dir)
        except ValueError:
            continue
        if found:
            return found
    return None


@dataclass(frozen=True)
class _Read:
    stamp: tuple[int, int, int]  # (inode, mtime_ns, size) when it was read
    upto: int  # where the last whole line read ends
    cwd: str | None
    base_dir: str | None = None


class TranscriptCwds:
    """The latest folder of each transcript asked about, kept by its version."""

    def __init__(self) -> None:
        self._read: dict[str, _Read] = {}
        self._lock = threading.Lock()
        self.reads = 0  # files opened to read: what tests count

    def latest(self, transcript: str, base_dir: str | None = None) -> str | None:
        """The folder its latest line that names one was written in; None when none does (or it is gone)."""
        try:
            st = os.stat(transcript)
        except OSError:
            with self._lock:
                self._read.pop(transcript, None)
            return None
        stamp = (st.st_ino, st.st_mtime_ns, st.st_size)
        with self._lock:
            known = self._read.get(transcript)
        if known is not None and known.stamp == stamp and known.base_dir == base_dir:
            return known.cwd
        if (
            known is not None
            and known.base_dir == base_dir
            and known.stamp[0] == st.st_ino
            and known.upto <= st.st_size
        ):
            read = self._appended(transcript, known, stamp, base_dir)
        else:
            read = self._from_end(transcript, stamp, base_dir)
        with self._lock:
            self._read[transcript] = read
        return read.cwd

    def forget(self, keep: set[str]) -> None:
        """Drops what was read of transcripts no longer asked about."""
        with self._lock:
            self._read = {k: v for k, v in self._read.items() if k in keep}

    def _appended(self, transcript: str, known: _Read, stamp: tuple[int, int, int], base_dir: str | None) -> _Read:
        self.reads += 1
        try:
            with Path(transcript).open("rb") as f:
                f.seek(known.upto)
                data = f.read(stamp[2] - known.upto)
        except OSError:
            return known
        whole = data.rfind(b"\n") + 1  # a line still being written is read once it ends
        cwd = last_cwd_in(data[:whole].splitlines(), base_dir) or known.cwd
        return _Read(stamp, known.upto + whole, cwd, base_dir)

    def _from_end(self, transcript: str, stamp: tuple[int, int, int], base_dir: str | None) -> _Read:
        self.reads += 1
        size, upto = stamp[2], 0
        try:
            with Path(transcript).open("rb") as f:
                for back in FIRST_READS:
                    start = max(0, size - back)
                    f.seek(start)
                    data = f.read(size - start)
                    whole = data.rfind(b"\n") + 1
                    upto = start + whole
                    lines = data[:whole].splitlines()
                    if start > 0 and lines:
                        lines = lines[1:]  # it starts inside a line
                    if (cwd := last_cwd_in(lines, base_dir)) or start == 0:
                        return _Read(stamp, upto, cwd, base_dir)
        except OSError:
            return _Read(stamp, 0, None, base_dir)
        return _Read(stamp, upto, None, base_dir)  # none that far back: only what comes after is read
