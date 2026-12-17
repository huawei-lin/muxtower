"""The file a session's tool guard decides from (`hooks/guard.py`): {"allowed": [names, or prefixes ending in "*"]},
beside its hook settings. Kept apart from the guard: its code is in the concierge's launch stamp (`concierge/stamp.py`),
so a change there starts the concierge again, and helpers for the daemon are no reason to."""

import json
from pathlib import Path


def guard_file(folder: Path, session_id: str) -> Path:
    return folder / f"{session_id}.guard.json"


def guard_text(patterns: tuple[str, ...] | list[str]) -> str:
    return json.dumps({"allowed": list(patterns)})


def read_guard(path: Path) -> list[str] | None:
    """What a guard file allows; None when it is missing or not one (which the guard itself blocks on)."""
    try:
        patterns = json.loads(path.read_text(encoding="utf-8"))["allowed"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(patterns, list) or not all(isinstance(p, str) for p in patterns):
        return None
    return patterns
