"""The router's MAC address, from the system's ARP table: found, or why not (`Unknown`), never a silent "none"."""

import errno
import logging
import re
import socket
import sys
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from ipaddress import IPv4Address

from muxtower.lan.commands import CommandFailed, CommandTimeout, Read, Run, ScanError
from muxtower.lan.networks import mac_address
from muxtower.lan.services import Services

logger = logging.getLogger("muxtower.lan")


class Unknown(StrEnum):
    """Why the router's MAC address is not known, in the words the owner reads."""

    COMMAND = "the system's address lookup failed"
    TIMEOUT = "the system's address lookup timed out"
    NO_ENTRY = "the system has no entry for the router"
    INCOMPLETE = "the router did not answer"
    OTHER_INTERFACE = "the router was seen on another interface only"
    REFUSED = "the system refused to send to the router"
    UNSENT = "the system could not send to the router"


class Sent(StrEnum):
    """What became of one datagram to the router."""

    SENT = "sent"
    REFUSED = "refused"
    FAILED = "failed"


# A firewall that drops what this machine sends gives EPERM; without a route it is EHOSTUNREACH.
_FAILURES = {errno.EHOSTUNREACH: Sent.REFUSED, errno.EPERM: Sent.REFUSED}


@dataclass(frozen=True)
class Entry:
    """One line of the ARP table; no MAC address while the system is still asking for it."""

    address: str
    interface: str
    mac: str | None


@dataclass(frozen=True)
class Lookup:
    mac: str | None = None
    why: Unknown | None = None


def find(entries: list[Entry], gateway: IPv4Address, interface: str) -> Lookup:
    """The router's entry on this interface. A complete one wins over an incomplete one beside it (macOS keeps a
    scoped and an unscoped entry); one on another interface is no answer for this one."""
    same = [entry for entry in entries if entry.address == str(gateway)]
    here = [entry for entry in same if entry.interface == interface]
    if mac := next((entry.mac for entry in here if entry.mac), None):
        return Lookup(mac)
    if here:
        return Lookup(why=Unknown.INCOMPLETE)
    return Lookup(why=Unknown.OTHER_INTERFACE if any(entry.mac for entry in same) else Unknown.NO_ENTRY)


def linux_arp(table: str) -> list[Entry]:
    """/proc/net/arp. Flag 0x2 marks a complete entry (a stale one too); without it the kernel is still asking, or
    gave up."""
    found = []
    for line in table.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 6:
            continue
        try:
            complete = int(fields[2], 16) & 0x2
        except ValueError:
            continue
        found.append(Entry(fields[0], fields[5], mac_address(fields[3]) if complete else None))
    return found


_MAC_ENTRY = re.compile(r"\(([0-9.]+)\) at (\S+) on (\S+)")


def mac_arp(output: str) -> list[Entry]:
    """`arp -n <address>`, a line per interface that has an entry: "? (192.168.77.1) at 2:0:5e:0:53:1 on en0
    ifscope [ethernet]", "… at (incomplete) on en0 …". "… -- no entry" is no line."""
    matches = (_MAC_ENTRY.search(line) for line in output.splitlines())
    return [Entry(m.group(1), m.group(3), mac_address(m.group(2))) for m in matches if m]


def linux_router(read: Read) -> list[Entry] | Unknown:
    try:
        return linux_arp(read("/proc/net/arp"))
    except ScanError:
        return Unknown.COMMAND  # no router identified: nothing opens, nothing bound closes for it


def mac_router(
    gateway: IPv4Address, interface: str, own: tuple[IPv4Address, ...], run: Run, services: Services
) -> Lookup:
    """From the ARP table, else from the system's network configuration (`services.py`)."""
    router = _arp_router(gateway, interface, run)
    if router.mac:
        return router
    mac = services.router(gateway, interface, own)
    return Lookup(mac) if mac else router


def _arp_router(gateway: IPv4Address, interface: str, run: Run) -> Lookup:
    try:
        output = run(["/usr/sbin/arp", "-n", str(gateway)])
    except CommandTimeout:
        return Lookup(why=Unknown.TIMEOUT)
    except CommandFailed as exc:
        if "no entry" not in exc.output:
            return Lookup(why=Unknown.COMMAND)
        output = exc.output
    except ScanError:
        return Lookup(why=Unknown.COMMAND)
    return find(mac_arp(output), gateway, interface)


def probe_router(gateway: IPv4Address, source: IPv4Address) -> Sent:
    """One UDP datagram to the router's discard port (9), sent from the interface's own address: the kernel
    resolves the router's MAC address to send it, so the ARP table has it to read. Nothing answers it."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((str(source), 0))
            sock.sendto(b"", (str(gateway), 9))
    except OSError as exc:
        logger.debug("router probe from %s failed: %s", source, exc.strerror or exc)
        return _FAILURES.get(exc.errno or 0, Sent.FAILED)
    return Sent.SENT


Probe = Callable[[IPv4Address, IPv4Address], Sent]


def router_probe(platform: str | None = None) -> Probe | None:
    """How to have the system look the router up, or None: not on macOS, where anything sent to a local address may
    raise the Local Network prompt. What the system knows by itself is read there, and read again."""
    return None if (platform or sys.platform) == "darwin" else probe_router
