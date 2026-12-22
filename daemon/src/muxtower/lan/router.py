"""The router's MAC address, from the system's ARP table: found, or why not (`Unknown`), never a silent "none"."""

import errno
import logging
import re
import socket
import sys
from dataclasses import dataclass
from enum import StrEnum
from ipaddress import IPv4Address

from muxtower.lan.commands import CommandFailed, CommandTimeout, Read, Run, ScanError
from muxtower.lan.networks import mac_address

logger = logging.getLogger("muxtower.lan")


class Unknown(StrEnum):
    """Why the router's MAC address is not known, in the words the owner reads."""

    COMMAND = "the system's address lookup failed"
    TIMEOUT = "the system's address lookup timed out"
    NO_ENTRY = "the system has no entry for the router"
    INCOMPLETE = "the router did not answer"
    OTHER_INTERFACE = "the router was seen on another interface only"
    DOWN = "the router stopped answering"
    REFUSED = "the system refused to send to the router"
    UNSENT = "the system could not send to the router"


class Sent(StrEnum):
    """What became of one datagram to the router."""

    SENT = "sent"
    DOWN = "down"
    REFUSED = "refused"
    FAILED = "failed"


# macOS, from XNU's source, not seen on a machine: a send to an address whose ARP requests went unanswered fails
# with EHOSTDOWN for 20 s (net/route.c), and the send that starts those 20 s with EHOSTUNREACH (netinet/in_arp.c).
# A send that policy denies fails with EHOSTUNREACH (netinet/ip_output.c); that the missing Local Network
# permission is told this way, or with EPERM, is assumed. So one EHOSTUNREACH proves no denial (`identify.py`).
# Linux: a firewall that drops what this machine sends gives EPERM.
_FAILURES = {errno.EHOSTDOWN: Sent.DOWN, errno.EHOSTUNREACH: Sent.REFUSED, errno.EPERM: Sent.REFUSED}


def couldnt_read(why: Unknown) -> str:
    return f"couldn't read the router's hardware address: {why}"


def next_step(why: Unknown, gateway: object, platform: str = sys.platform) -> str:
    """The one thing to do about it, once the command's own retries are used up."""
    if why is Unknown.DOWN:
        step = "Wait 20 s"
    elif why is Unknown.REFUSED and platform == "darwin":
        step = "Allow your terminal app in System Settings > Privacy & Security > Local Network"
    elif why is Unknown.REFUSED:
        step = "A firewall or a missing route may be blocking sends to the router: fix that"
    elif why is Unknown.OTHER_INTERFACE:
        step = "Two interfaces are on this network: turn one of them off"
    elif why in (Unknown.COMMAND, Unknown.TIMEOUT):
        look = f"arp -n {gateway}" if platform == "darwin" else "cat /proc/net/arp"
        step = f"See what `{look}` says"
    else:
        step = f"Check that `ping {gateway}` gets an answer, or that this machine reaches the internet"
    return f"{step}, then run `muxtower expose lan`."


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


def mac_router(gateway: IPv4Address, interface: str, run: Run) -> Lookup:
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
