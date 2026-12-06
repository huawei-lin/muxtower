from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from muxtower.sessions.ports import ClaudeProcessPort


class LoginStatus(StrEnum):
    PRESENT = "present"
    MISSING = "missing"
    EXPIRED = "expired"
    UNREADABLE = "unreadable"


@dataclass(frozen=True)
class ScopedProcesses:
    panes: ClaudeProcessPort
    transcript: Callable[[str], str | None]


@dataclass(frozen=True)
class LoginAdapter:
    check: Callable[[Path, float], LoginStatus]
    processes: Callable[[Path, Path], ScopedProcesses]
    label: Callable[[Path], Callable[[], str | None]]
    unsupported_platforms: frozenset[str] = frozenset()
