"""Ends processes a closed pane left running (`sessions/stopping.py`): read from /proc (`procfs.py`, which
falls back to the kernel or `ps` elsewhere), signalled by pid, never by name or pattern."""

import os
from pathlib import Path

from muxtower.infra.procfs import Children, alive, argv_of, started_at
from muxtower.terminal.ports import Proc

FAMILY_DEPTH = 8  # generations below the pane's process: an agent, its tools, the servers they start


class ProcfsReaper:
    def family(self, pid: int) -> list[Proc]:
        found: list[Proc] = []
        seen: set[int] = set()
        children = Children()
        generation = [(pid, 0)]
        for _ in range(FAMILY_DEPTH + 1):  # parents first, a generation at a time
            below: list[tuple[int, int]] = []
            for member, parent in generation:
                if member in seen:
                    continue
                seen.add(member)
                if member > 1 and member != os.getpid() and (started := started_at(member)) is not None:
                    found.append(Proc(member, started, parent, _names(member)))
                below += [(child, member) for child in children(member)]
            generation = below
        return found

    def running(self, proc: Proc) -> bool:
        return alive(proc.pid) and started_at(proc.pid) == proc.started

    def signal(self, pid: int, signal: int) -> None:
        try:
            os.kill(pid, signal)
        except ProcessLookupError:  # it ended between the check and the signal
            pass


def _names(pid: int) -> tuple[str, ...]:
    """The names it runs as: its executable's and its argv[0]'s, without their folders (either may be unreadable)."""
    names: list[str] = []
    try:
        names.append(os.path.basename(os.readlink(f"/proc/{pid}/exe")))
    except OSError:
        pass
    argv = argv_of(pid)
    if argv and argv[0]:
        names.append(Path(argv[0]).name)
    return tuple(dict.fromkeys(names))
