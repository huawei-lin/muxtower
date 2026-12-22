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
    processes: Callable[[Path, Path, str], ScopedProcesses]  # (home, /proc, the runtime's binary)
    label: Callable[[Path], Callable[[], str | None]]
    unsupported_platforms: frozenset[str] = frozenset()
    # Where `label` reads the account of the daemon's own environment, from (the user's home, the runtime's
    # home, whether its home variable moved it); None: the runtime's home (`agents/accounts.py`).
    label_root: Callable[[Path, Path, bool], Path] | None = None
    # The file its sign-in is kept in, in the runtime's home; None: not known.
    file: str | None = None
    # Variables that, set with no sign-in to read, make the account "API key".
    api_key_vars: tuple[str, ...] = ()
