"""The auto-compact window an agent's owner set, read from the agent's own settings files (`[usage.compact]`),
read-only and never past MAX_BYTES. Which files and keys is the runtime's TOML's to say; this only reads them.
A file missing, unreadable or not parsing says nothing (the model's window then serves)."""

import json
import logging
import os
import re
import tomllib
from pathlib import Path
from typing import Any

from muxtower.tokens.spec import CompactSetting

logger = logging.getLogger("muxtower.tokens")

MAX_BYTES = 1_000_000
SPELLING = re.compile(r"\[[^\]]*\]$")  # a model key's suffix, `[1m]`: the same model


def _load(path: Path, fmt: str) -> dict[str, Any] | None:
    try:
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            return None
        text = path.read_text(encoding="utf-8")
        data = json.loads(text) if fmt == "json" else tomllib.loads(text)
    except (OSError, ValueError) as exc:
        logger.debug("settings file %s not read: %s", path, exc)
        return None
    return data if isinstance(data, dict) else None


def names_model(key: str, model: str) -> bool:
    """Whether a settings key names `model`: its id, a dated or `[…]` spelling of it."""
    key = SPELLING.sub("", key)
    return bool(key) and (model == key or model.startswith(f"{key}-") or key.startswith(f"{model}-"))


def _at(data: Any, path: str, model: str | None) -> object:
    for part in path.split("."):
        if not isinstance(data, dict):
            return None
        if part == "*":
            if model is None:
                return None
            data = next((v for k, v in data.items() if names_model(str(k), model)), None)
        else:
            data = data.get(part)
    return data


def _tokens(value: object, least: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if value >= max(least, 1) else None


def compact_window(setting: CompactSetting, home: Path | None, cwd: str | None, model: str | None) -> int | None:
    """Blocking. The window set for `model`: the last file that sets one wins; within a file, its per-model key."""
    found: int | None = None
    for pattern in setting.files:
        base, rest = (home, pattern.removeprefix("{home}/")) if pattern.startswith("{home}/") else (
            Path(cwd) if cwd else None, pattern.removeprefix("{cwd}/"))  # fmt: skip
        if base is None:
            continue
        data = _load(base / os.path.normpath(rest), setting.format)
        if data is None:
            continue
        for key in (setting.model_key, setting.key):
            if key and (raw := _at(data, key, model)) is not None:
                found = _tokens(raw, setting.min_tokens)  # "auto" (or a value it refuses) sets it back to auto
                break
    return found
