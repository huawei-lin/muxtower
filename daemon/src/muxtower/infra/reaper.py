"""Ends processes a closed pane left running (`sessions/stopping.py`): read from /proc (`procfs.py`, which
falls back to the kernel or `ps` elsewhere), signalled by pid, never by name or pattern."""

import os

from muxtower.infra.procfs import Children, alive, family, started_at
from muxtower.terminal.ports import Proc

FAMILY_DEPTH = 8  # generations below the pane's process: an agent, its tools, the servers they start


class ProcfsReaper:
    def family(self, pid: int) -> list[Proc]:
        found = []
        for member in dict.fromkeys(family(pid, Children(), FAMILY_DEPTH)):
            if member > 1 and member != os.getpid() and (started := started_at(member)) is not None:
                found.append(Proc(member, started))
        return found

    def running(self, proc: Proc) -> bool:
        return alive(proc.pid) and started_at(proc.pid) == proc.started

    def signal(self, pid: int, signal: int) -> None:
        try:
            os.kill(pid, signal)
        except ProcessLookupError:  # it ended between the check and the signal
            pass
