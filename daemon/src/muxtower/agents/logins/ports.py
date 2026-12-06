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
