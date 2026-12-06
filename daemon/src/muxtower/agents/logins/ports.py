from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol


class LoginStatus(StrEnum):
    PRESENT = "present"
    MISSING = "missing"
    EXPIRED = "expired"
    UNREADABLE = "unreadable"


class LoginCheck(Protocol):
    def __call__(self, root: Path, now: float) -> LoginStatus: ...


@dataclass(frozen=True)
class LoginAdapter:
    check: LoginCheck
    default_folder: str
    unsupported_platforms: frozenset[str] = frozenset()
    auth_overrides: tuple[str, ...] = ()

    def default_auth_override(self, env: Mapping[str, str]) -> bool:
        return any(env.get(name) for name in self.auth_overrides)
