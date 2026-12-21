"""Bounded, lossless JSON edits shared by the local agy installers."""

import fcntl
import json
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

HTTP_TAG = "muxtower-agy-http-v1"
LIMIT = 1024 * 1024


def path_for(name: str) -> Path:
    folder = Path.home()
    for part in (".gemini", "config"):
        folder /= part
        if folder.is_symlink():
            raise ValueError("unsupported configuration directory")
    return folder / name


@contextmanager
def locked(path: Path, remove: bool) -> Iterator[None]:
    # Serialize both event installers on the directory, since the file itself is replaced.
    if not remove:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def read(path: Path) -> str | None:
    try:
        entry = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1 or entry.st_size > LIMIT:
        raise ValueError("unsupported configuration file")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        if not os.path.samestat(entry, os.fstat(stream.fileno())):
            raise ValueError("configuration file changed")
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("configuration too large")
    return raw.decode("utf-8")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def parse(raw: str | None) -> dict[str, Any]:
    if raw is None:
        return {}
    try:
        data = json.loads(raw, object_pairs_hook=_unique)
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        # Reformatting must not round a setting the owner already had.
        if json.loads(json.dumps(data, allow_nan=False), parse_float=Decimal) != json.loads(raw, parse_float=Decimal):
            raise ValueError("lossy configuration")
    except (RecursionError, ArithmeticError) as exc:
        raise ValueError("invalid configuration") from exc
    return data


def unchanged(path: Path, original: str | None) -> None:
    if path_for(path.name) != path or read(path) != original:
        raise ValueError("configuration changed during edit")
