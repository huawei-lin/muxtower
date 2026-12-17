"""A helper has its own rollout, even when its parent holds both files open."""

import json
import os
import stat
from typing import Any


def child_of(payload: dict[str, Any]) -> str | None:
    """None for a main thread, an empty string for a helper without a known parent."""
    source = payload.get("source")
    if not isinstance(source, dict) or "subagent" not in source:
        return None
    parent = payload.get("parent_thread_id")
    return parent if isinstance(parent, str) else ""


def rollout_parent(path: str) -> str | None:
    """Read only the metadata line. An empty file can still be waiting for its first write."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return None
        with open(path, "rb") as stream:
            record = json.loads(stream.readline(4 * 1024 * 1024))
    except (OSError, ValueError):
        return None
    if isinstance(record, dict) and record.get("type") == "session_meta" and isinstance(record.get("payload"), dict):
        return child_of(record["payload"])
    return None
