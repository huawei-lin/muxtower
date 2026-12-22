"""Where a pairing request came from, for the device that is asked to allow it (`auth/requests.py`).

The route that makes one is public, so an agent on the daemon's own machine can make one too and put its code in
front of the owner: allowed, it would hand that agent one-time codes for every daemon the phone has. The phone
therefore says so whenever a request was made on this machine (loopback, an address of its own, or a connection
whose peer is the address it reached). The address is the client `net.ClientAddress` finds: behind a proxy on this
machine that sends no X-Forwarded-For every request looks made here (docs/install.md)."""

import ipaddress
import logging
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from enum import StrEnum

logger = logging.getLogger("muxtower")

TAILNET = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
PRIVATE = tuple(
    ipaddress.ip_network(cidr)
    for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "fc00::/7", "fe80::/10")
)
OWN_ADDRESSES_SECONDS = 60.0


class SourceKind(StrEnum):
    THIS_MACHINE = "this_machine"
    PRIVATE = "private"  # a private network (RFC 1918, IPv6 ULA, link-local)
    TAILNET = "tailnet"  # Tailscale's shared range (100.64.0.0/10, its own IPv6 prefix)
    INTERNET = "internet"


# The words the phone shows (the app shows them as given, so every client says the same).
CAUTIONS = {
    SourceKind.THIS_MACHINE: (
        "Made on the computer muxtower runs on: an agent there could have made it. "
        "Allow only if you are at that computer."
    ),
    SourceKind.INTERNET: "This device is on the internet, not on your network.",
}


def _ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        ip = ipaddress.ip_address(value.strip().split("%")[0])
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def classify(address: str, own: set[str], local: str | None = None) -> SourceKind:
    """`address`: the client; `own`: this machine's addresses; `local`: the address its connection reached, when the
    client is the connection's own peer. What is no IP address (a Unix socket's peer) counts as this machine."""
    ip = _ip(address)
    if ip is None or ip.is_loopback or ip.is_unspecified:
        return SourceKind.THIS_MACHINE
    if str(ip) in own or (local is not None and (here := _ip(local)) is not None and here == ip):
        return SourceKind.THIS_MACHINE
    if any(ip in net for net in TAILNET):
        return SourceKind.TAILNET
    if any(ip in net for net in PRIVATE):
        return SourceKind.PRIVATE
    return SourceKind.INTERNET


def assigned(output: str) -> set[str]:
    """Every address in `ip addr` or `ifconfig` output (its `inet`/`inet6` lines), normalised."""
    found = set()
    for line in output.splitlines():
        fields = line.split()
        if len(fields) > 1 and fields[0] in ("inet", "inet6") and (ip := _ip(fields[1].split("/")[0])) is not None:
            found.add(str(ip))
    return found


def read_own_addresses() -> set[str]:
    """Blocking. This machine's addresses; none when they cannot be listed (then only loopback and the connection's
    own address say "this machine")."""
    command = ["/sbin/ifconfig", "-a"] if sys.platform == "darwin" else ["ip", "addr", "show"]
    try:
        out = subprocess.run(command, capture_output=True, text=True, check=True, timeout=5).stdout  # noqa: S603
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("cannot list this machine's addresses for pairing requests (%s)", exc)
        return set()
    return assigned(out)


class OwnAddresses:
    """This machine's addresses, read again at most once a minute (called from a request's thread)."""

    def __init__(self, read: Callable[[], set[str]] = read_own_addresses, clock: Callable[[], float] = time.monotonic):
        self.read = read
        self.clock = clock
        self._lock = threading.Lock()
        self._at: float | None = None
        self._addresses: set[str] = set()

    def __call__(self) -> set[str]:
        with self._lock:
            stale = self._at is None or self.clock() - self._at > OWN_ADDRESSES_SECONDS
        if stale:
            addresses = self.read()  # never under the lock: it runs a command
            with self._lock:
                self._addresses, self._at = addresses, self.clock()
        with self._lock:
            return set(self._addresses)
