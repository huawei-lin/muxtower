"""Asking for the MAC address of a router the ARP table lacks, for a command that needs the answer now.

macOS sends one ARP request for a packet to an unresolved address, at most one a second, and sends none again by
itself: a single datagram whose request or answer is lost (a phone's hotspot asleep, busy Wi-Fi) never resolves,
however long one waits. So the datagram is sent again. At most five in a row: a sixth unanswered one makes macOS
refuse the address for 20 s."""

import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from ipaddress import IPv4Address

from muxtower.lan.commands import ScanError
from muxtower.lan.router import Sent, Unknown, probe_router
from muxtower.lan.scan import Interface, Scan, scan

PROBES = 5
PROBE_EVERY = 1.1
LOOK_EVERY = 0.25
GIVE_UP = 6.0  # seconds, and the one look then under way


@dataclass
class Ports:
    """What identifying does outside the process, replaced in tests."""

    scan: Callable[[], Scan] = scan
    probe: Callable[[IPv4Address, IPv4Address], Sent] = probe_router
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic


def missing(found: Scan) -> list[Interface]:
    """The interfaces LAN mode could serve whose router's MAC address is not known."""
    return [i for i in found.usable() if i.addresses and i.gateway is not None and i.mac is None]


def _probe(interface: Interface, ports: Ports) -> Sent:
    gateway = interface.gateway
    if gateway is None:
        return Sent.FAILED
    source = next((a for a in interface.addresses if gateway in a.network), interface.addresses[0])
    return ports.probe(gateway, source.ip)


def _with_routers(found: Scan, again: Scan) -> Scan:
    """`found` with the MAC addresses `again` knows, for interfaces that did not change in between: a network
    joined meanwhile is not one the owner was asked about."""
    now = {i.name: i for i in again.interfaces}

    def one(interface: Interface) -> Interface:
        new = now.get(interface.name)
        if interface.mac or new is None:
            return interface
        if (new.addresses, new.gateway) != (interface.addresses, interface.gateway):
            return interface
        return replace(interface, mac=new.mac, why=new.why)

    return Scan(tuple(one(i) for i in found.interfaces))


def _why(interface: Interface, sent: list[Sent]) -> Unknown | None:
    """Why the router stayed unknown, once what became of the datagrams is known too. The system refuses to send
    for want of a permission every time; refused once and not again, it gave the address up by itself."""
    if interface.why not in (Unknown.NO_ENTRY, Unknown.INCOMPLETE) or not sent or Sent.SENT in sent:
        return interface.why
    if Sent.DOWN in sent:
        return Unknown.DOWN
    return Unknown.REFUSED if set(sent) == {Sent.REFUSED} else Unknown.UNSENT


def identify(found: Scan, ports: Ports) -> Scan:
    """Blocking, up to GIVE_UP. The scan with the routers that answered; `why` says what kept the others."""
    began = ports.clock()
    probes, next_probe = 0, began
    sent: dict[str, list[Sent]] = {}
    while unknown := missing(found):
        now = ports.clock()
        if now - began >= GIVE_UP:
            break
        if probes < PROBES and now >= next_probe:
            for interface in unknown:
                sent.setdefault(interface.name, []).append(_probe(interface, ports))
            probes, next_probe = probes + 1, now + PROBE_EVERY
        ports.sleep(LOOK_EVERY)
        try:
            found = _with_routers(found, ports.scan())
        except ScanError:
            continue  # this look failed: the next one may not
    return Scan(tuple(i if i.mac else replace(i, why=_why(i, sent.get(i.name, []))) for i in found.interfaces))
