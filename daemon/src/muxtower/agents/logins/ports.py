from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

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


class OwnLabels(Protocol):
    """The accounts the daemon's own environment runs its agents as (`agents/accounts.py`)."""

    def claude(self) -> str | None: ...

    def codex(self) -> str | None: ...


@dataclass(frozen=True)
class LoginAdapter:
    check: Callable[[Path, float], LoginStatus]
    processes: Callable[[Path, Path], ScopedProcesses]
    label: Callable[[Path], Callable[[], str | None]]
    unsupported_platforms: frozenset[str] = frozenset()
    # The account of a session run in the daemon's own environment, as `Accounts` reads it (an API key
    # counts, a configured home is honoured); None: read from the runtime's default home with `label`.
    own_label: Callable[[OwnLabels], str | None] | None = None
