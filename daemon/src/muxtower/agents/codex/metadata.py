"""Identity of the logical thread in a rollout, independent of its terminal's focus."""

import json
import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from typing import Any
from uuid import UUID


def attached(payload: dict[str, Any]) -> bool:
    return (
        payload.get("thread_source") == "tui_side_chat"
        or payload.get("attached_thread") not in (None, False)
        or payload.get("attached_to_thread_id") is not None
    )


def child_of(payload: dict[str, Any]) -> str | None:
    """None for a main thread, an empty string for a helper without a known parent."""
    if attached(payload):
        # An ordinary fork also has forked_from_id. Only follow it for an attachment.
        parent = payload.get("attached_to_thread_id") or payload.get("forked_from_id")
    elif isinstance(payload.get("source"), dict) and "subagent" in payload["source"]:
        parent = payload.get("parent_thread_id")
    else:
        return None
    return parent if isinstance(parent, str) else ""


def metadata(path: str) -> dict[str, Any] | None:
    """Only a complete first record can establish the thread owning an event."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return None
        with open(path, "rb") as stream:
            line = stream.readline(4 * 1024 * 1024)
        if not line.endswith(b"\n"):
            return None
        record = json.loads(line)
    except (OSError, ValueError, RecursionError):
        return None
    if isinstance(record, dict) and record.get("type") == "session_meta":
        payload = record.get("payload")
        if isinstance(payload, dict):
            return payload
    return None


def rollout_parent(path: str) -> str | None:
    payload = metadata(path)
    return child_of(payload) if payload is not None else None


def standalone(path: str) -> bool:
    payload = metadata(path)
    return payload is not None and child_of(payload) is None


def indexed(home: str, thread: str) -> str | None:
    """Resolve a pathless report or pre-upgrade binding without scanning the home."""
    try:
        root = Path(home).resolve(strict=True)
        db = root / "state_5.sqlite"
        if not db.is_file() or db.is_symlink() or str(UUID(thread)) != thread:
            return None
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=0)) as conn:
            row = conn.execute("SELECT rollout_path FROM threads WHERE id = ?", (thread,)).fetchone()
        return row[0] if row and isinstance(row[0], str) else None
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        return None


def identify(home: str, path: str) -> tuple[str, bool, bool] | None:
    """Verify a managed hook against its launch home. Return id, helper, attached."""
    try:
        root = Path(home).resolve(strict=True)
        file = Path(path)
        if (
            not file.name.startswith("rollout-")
            or not file.is_absolute()
            or file.is_symlink()
            or not file.resolve(strict=True).is_relative_to(root / "sessions")
        ):
            return None
        payload = metadata(path)
        if not payload:
            return None
        thread = payload.get("id")
        if not isinstance(thread, str) or str(UUID(thread)) != thread or not file.name.endswith(f"-{thread}.jsonl"):
            return None
        return thread, child_of(payload) is not None, attached(payload)
    except (OSError, RuntimeError, ValueError):
        return None
