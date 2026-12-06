import json
import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

from muxtower.agents.logins.ports import LoginStatus


def read_login(path: Path) -> dict[str, Any] | LoginStatus:
    try:
        if not path.resolve().is_relative_to(path.parent.resolve()):
            return LoginStatus.UNREADABLE
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return LoginStatus.MISSING
    except (OSError, RuntimeError, ValueError):
        return LoginStatus.UNREADABLE
    return data if isinstance(data, dict) else LoginStatus.UNREADABLE


def token_present(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def expiry_status(expiry: object, now: float, refresh: object) -> LoginStatus:
    if (
        isinstance(expiry, int | float)
        and not isinstance(expiry, bool)
        and 0 < expiry <= now
        and math.isfinite(expiry)
        and not token_present(refresh)
    ):
        return LoginStatus.EXPIRED
    return LoginStatus.PRESENT


class CachedLabel:
    """A value read from a file, again only when the file changed."""

    def __init__(self, path: Path, read: Callable[[dict[str, Any]], str | None]) -> None:
        self.path = path
        self.read = read
        self._stamp: tuple[int, int, int] | None = None
        self._value: str | None = None

    def __call__(self) -> str | None:
        try:
            stat = self.path.stat()
            stamp = stat.st_ino, stat.st_mtime_ns, stat.st_size
        except OSError:
            self._stamp, self._value = None, None
            return None
        if stamp != self._stamp:
            try:
                data = json.loads(self.path.read_text())
                self._value = self.read(data) if isinstance(data, dict) else None
            except (OSError, ValueError):
                self._value = None
            self._stamp = stamp
        return self._value
