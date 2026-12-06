import json
import math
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
