"""Which TCP port a pane's own process family listens on, on 127.0.0.1 (Linux: `/proc/net/tcp` gives each
listening socket's inode, `/proc/<pid>/fd` which process holds it). What a linked server is found by, and checked
by before muxtower sends it credentials: a port another process listens on is never sent them. A listener on
another address (0.0.0.0, a LAN address) is not one muxtower links to."""

import os
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from muxtower.infra.procfs import Children, family
from muxtower.infra.reaper import FAMILY_DEPTH

LISTEN = "0A"  # TCP_LISTEN, as /proc/net/tcp writes a socket's state
LOOPBACK = "0100007F"  # 127.0.0.1, as /proc/net/tcp writes it (little-endian hex)
LISTEN_TIMEOUT = 15.0  # seconds a pane's agent has to start listening
POLL_SECONDS = 0.25


def loopback_listeners(proc: Path = Path("/proc")) -> dict[int, int]:
    """Socket inode → port of every TCP socket listening on 127.0.0.1."""
    found: dict[int, int] = {}
    try:
        lines = (proc / "net" / "tcp").read_text().splitlines()[1:]
    except OSError:
        return found
    for line in lines:
        fields = line.split()
        if len(fields) < 10 or fields[3] != LISTEN:
            continue
        address, _, port = fields[1].partition(":")
        if address == LOOPBACK:
            try:
                found[int(fields[9])] = int(port, 16)
            except ValueError:
                continue
    return found


def socket_inodes(pids: Iterable[int], proc: Path = Path("/proc")) -> set[int]:
    """The inodes of the sockets these processes hold open."""
    found: set[int] = set()
    for pid in pids:
        try:
            fds = list((proc / str(pid) / "fd").iterdir())
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(fd)
            except OSError:
                continue
            if target.startswith("socket:[") and target.endswith("]"):
                found.add(int(target[8:-1]))
    return found


def family_ports(pids: Iterable[int], proc: Path = Path("/proc")) -> set[int]:
    """The ports on 127.0.0.1 these processes listen on."""
    listeners = loopback_listeners(proc)
    return {listeners[inode] for inode in socket_inodes(pids, proc) if inode in listeners}


def pane_family(pane_pid: int, proc: Path = Path("/proc")) -> list[int]:
    return list(family(pane_pid, Children(proc), FAMILY_DEPTH))


def owns(port: int, pane_pid: int, proc: Path = Path("/proc")) -> bool:
    """Whether the listener on 127.0.0.1:`port` is the pane's own (its process or one it started)."""
    return port in family_ports(pane_family(pane_pid, proc), proc)


def wait_for_listener(
    pane_pid: int, refused: Iterable[int] = (), timeout: float = LISTEN_TIMEOUT, proc: Path = Path("/proc"),
    clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
) -> int | None:  # fmt: skip
    """Blocking. The one port on 127.0.0.1 the pane's process family listens on, once it does; None when it does
    not within `timeout`, or listens on more than one (which is its server would be a guess), or only on a
    `refused` one (muxtower's own)."""
    deadline = clock() + timeout
    while True:
        ports = family_ports(pane_family(pane_pid, proc), proc) - set(refused)
        if len(ports) == 1:
            return ports.pop()
        if len(ports) > 1 or clock() >= deadline:
            return None
        sleep(POLL_SECONDS)
