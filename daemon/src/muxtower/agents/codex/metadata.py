"""Identity of the logical thread in a rollout, independent of its terminal's focus."""

import json
import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from typing import Any
from uuid import UUID

from muxtower.agents.home import within
from muxtower.infra.file_version import FileVersion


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


def _thread_id(path: str, payload: dict[str, Any]) -> str | None:
    thread = payload.get("id")
    try:
        if isinstance(thread, str) and str(UUID(thread)) == thread and path.endswith(f"-{thread}.jsonl"):
            return thread
    except ValueError:
        return None
    return None


def classify(version: FileVersion) -> tuple[str | None, bool]:
    """Standalone thread id and attachment evidence. Neither for helpers and incomplete files."""
    payload = metadata(version.path)
    if not payload or child_of(payload) is not None:
        return None, bool(payload and attached(payload))
    return _thread_id(version.path, payload), False


def query(home: Path, sql: str, args: tuple[object, ...], *, timeout: int = 1) -> list[tuple[Any, ...]]:
    """Read the account index. Closing a transaction alone would leave its WAL open."""
    try:
        db = (home / "state_5.sqlite").resolve(strict=True)
        if not db.is_file() or not within(home, db):
            return []
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=timeout)) as conn:
            return conn.execute(sql, args).fetchall()
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        return []


def indexed(home: str, thread: str, *, timeout: int = 0) -> str | None:
    """Resolve a thread without scanning the home or waiting for a lock on a hook."""
    try:
        if str(UUID(thread)) != thread:
            return None
    except ValueError:
        return None
    rows = query(Path(home), "SELECT rollout_path FROM threads WHERE id = ?", (thread,), timeout=timeout)
    return rows[0][0] if rows and isinstance(rows[0][0], str) else None


def managed_path(home: str, path: str) -> bool:
    """Containment is checked even when the file version has already been classified."""
    try:
        file = Path(path)
        return (
            file.name.startswith("rollout-")
            and file.is_absolute()
            and not file.is_symlink()
            and file.resolve(strict=True).is_relative_to(Path(home).resolve(strict=True) / "sessions")
        )
    except (OSError, RuntimeError, ValueError):
        return False


def identify(home: str, path: str) -> tuple[str, bool, bool] | None:
    """Verify a managed hook against its launch home. Return id, helper, attached."""
    payload = metadata(path) if managed_path(home, path) else None
    if not payload or not (thread := _thread_id(path, payload)):
        return None
    return thread, child_of(payload) is not None, attached(payload)


MAX_HISTORY_BASE_DEPTH = 16


def _codex_home(path: str) -> Path | None:
    """The Codex home owning a rollout under `<home>/sessions/...`."""
    current = Path(path).parent
    for _ in range(8):
        if current.name == "sessions":
            return current.parent
        if current.parent == current:
            break
        current = current.parent
    return None


def _find_rollout(path: str, thread_id: str) -> str | None:
    """Resolve `thread_id` to a rollout file in the same Codex home (or folder) as `path`."""
    try:
        if str(UUID(thread_id)) != thread_id:
            return None
    except ValueError:
        return None
    suffix = f"-{thread_id}.jsonl"
    home = _codex_home(path)
    if home is not None:
        found = indexed(str(home), thread_id)
        if found and found.endswith(suffix) and managed_path(str(home), found):
            return found
        sessions = home / "sessions"
        same_dir = Path(path).parent
        for group in (
            same_dir.glob(f"rollout-*{suffix}"),
            sessions.glob(f"*/*/*/rollout-*{suffix}"),
            sessions.glob(f"rollout-*{suffix}"),
        ):
            for candidate in group:
                cand_str = str(candidate)
                if managed_path(str(home), cand_str):
                    return cand_str
        return None
    same_dir = Path(path).parent
    try:
        root = same_dir.resolve(strict=True)
    except OSError:
        return None
    for candidate in same_dir.glob(f"rollout-*{suffix}"):
        try:
            if not candidate.is_symlink() and candidate.resolve(strict=True).parent == root and candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def _history_base(payload: dict[str, Any]) -> tuple[str, int] | None:
    """Codex 0.179+ paginated forks point at an immutable byte prefix of their parent rollout."""
    base = payload.get("history_base")
    if not isinstance(base, dict):
        return None
    thread_id = base.get("thread_id")
    end = base.get("end_byte_offset")
    if not isinstance(thread_id, str) or type(end) is not int or end < 0:
        return None
    return thread_id, end


def rollout_prefixes(path: str) -> list[tuple[str, int]]:
    """Ordered `(parent_path, end_byte_offset)` prefixes for a paginated Codex fork, oldest first.
    Bounded by depth and inode cycle detection; stops cleanly if an ancestor is missing, unreadable,
    or a helper thread."""
    try:
        st = os.stat(path)
    except OSError:
        return []
    seen: set[tuple[int, int]] = {(st.st_dev, st.st_ino)}
    chain: list[tuple[str, int]] = []
    current = path
    for _ in range(MAX_HISTORY_BASE_DEPTH):
        payload = metadata(current)
        if payload is None or child_of(payload) is not None:
            break
        ref = _history_base(payload)
        if ref is None:
            break
        parent_id, end_offset = ref
        parent_path = _find_rollout(current, parent_id)
        if parent_path is None:
            break
        try:
            pst = os.stat(parent_path)
        except OSError:
            break
        if not stat.S_ISREG(pst.st_mode):
            break
        key = (pst.st_dev, pst.st_ino)
        if key in seen:
            break
        parent_meta = metadata(parent_path)
        if parent_meta is None or child_of(parent_meta) is not None:
            break
        seen.add(key)
        bound = min(end_offset, pst.st_size)
        if bound > 0:
            chain.append((parent_path, bound))
        current = parent_path
    chain.reverse()
    return chain
