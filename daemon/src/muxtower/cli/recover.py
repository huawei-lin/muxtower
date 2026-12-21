"""Sessions a restart interrupted, from a terminal, without a command of their own: `muxtower` lists them
and offers to start them again (all, those picked, or not now), and `muxtower attach` on one starts it
again first. For a daemon nobody reaches from the app, or before one does."""

import sys
from typing import Any

from pydantic import TypeAdapter, ValidationError

from muxtower import __version__
from muxtower.cli.client import Daemon, DaemonError
from muxtower.sessions.models import Session

SESSIONS = TypeAdapter(list[Session])


def sessions_of(daemon: Daemon) -> list[Session]:
    """Every session the daemon lists (archived and hidden ones too), as the API's model."""
    return _sessions(daemon, daemon.request("GET", "/v1/sessions"))


def _sessions(daemon: Daemon, data: Any) -> list[Session]:
    """`data` as sessions; one this CLI cannot read means the running daemon is another version (after an
    upgrade, before its restart): said in one line, not a traceback."""
    try:
        return SESSIONS.validate_python(data)
    except ValidationError as exc:
        running = daemon.request("GET", "/v1/health").get("version")
        raise DaemonError(
            f"cannot read the daemon's sessions: the daemon runs muxtower {running}, this command "
            f"{__version__}; restart the daemon"
            if running != __version__
            else f"cannot read the daemon's sessions ({exc.error_count()} problems)"
        ) from exc


def _pick(sessions: list[Session], answer: str) -> list[Session] | None:
    """Which to start again from what was typed: a = all; numbers = those; nothing = none. None: not understood."""
    answer = answer.strip().lower()
    if not answer or answer in ("n", "no", "none"):
        return []
    if answer in ("a", "all"):
        return sessions
    words = answer.replace(",", " ").split()
    picked = [int(a) for a in words if a.isdigit()]
    if len(picked) != len(words) or any(not 1 <= n <= len(sessions) for n in picked):
        return None
    return [sessions[n - 1] for n in dict.fromkeys(picked)]


def offer(daemon: Daemon, sessions: list[Session]) -> None:
    """Below the status: the interrupted ones, numbered, and (in a terminal) whether to start them again."""
    waiting = [s for s in sessions if s.interrupted_at and not s.sleeping]
    if not waiting:
        return
    print(f"\n{len(waiting)} session{'s' if len(waiting) != 1 else ''} interrupted by a restart:")
    for i, s in enumerate(waiting, 1):
        where = f"@{s.machine} " if s.machine else ""
        print(f"  {i}. {s.name:<28} {s.runtime:<12} {where}{s.cwd}")
    if not sys.stdin.isatty():
        print("start them again in the app, or run `muxtower` in a terminal")
        return
    chosen = _pick(waiting, input("start again: all [a], some (e.g. 1 3), not now [Enter]: "))
    if chosen is None:
        print("not understood; nothing started", file=sys.stderr)
    elif chosen:
        for s in start_again(daemon, chosen):
            print(f"started {s.name} again")


def start_again(daemon: Daemon, sessions: list[Session]) -> list[Session]:
    return _sessions(daemon, daemon.request("POST", "/v1/recovery", {"session_ids": [s.id for s in sessions]}))
