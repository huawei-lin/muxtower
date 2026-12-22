"""Asking for the MAC address of a router the ARP table lacks, for a command that needs the answer now.

One datagram is one ARP request, and a request or its answer can be lost (a phone's hotspot asleep, busy Wi-Fi), so it
is asked again, a little over a second apart. Three times, then the command goes on without: nothing is refused for
want of the address. On macOS nothing is sent (`router.router_probe`): what the scan read is all there is."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from muxtower.lan.commands import ScanError
from muxtower.lan.router import Probe, Sent, Unknown, router_probe
from muxtower.lan.scan import Interface, Scan, scan

ASK_EVERY = 1.1
LOOK_EVERY = 0.25
GIVE_UP = 3.0  # seconds, and the one look then under way


@dataclass
class Ports:
    """What identifying does outside the process, replaced in tests."""

    scan: Callable[[], Scan] = scan
    probe: Probe | None = field(default_factory=router_probe)
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic


def missing(found: Scan) -> list[Interface]:
    """The interfaces LAN mode could serve whose router's MAC address is not known."""
    return [i for i in found.usable() if i.addresses and i.gateway is not None and i.mac is None]


def _ask(interface: Interface, probe: Probe) -> Sent:
    gateway = interface.gateway
    if gateway is None:
        return Sent.FAILED
    source = next((a for a in interface.addresses if gateway in a.network), interface.addresses[0])
    return probe(gateway, source.ip)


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
    """Why the router stayed unknown, once what became of the datagrams is known too."""
    if interface.why not in (Unknown.NO_ENTRY, Unknown.INCOMPLETE) or Sent.SENT in sent:
        return interface.why
    return Unknown.REFUSED if set(sent) == {Sent.REFUSED} else Unknown.UNSENT


def identify(found: Scan, ports: Ports) -> Scan:
    """Blocking, up to GIVE_UP. The scan with the routers that answered; `why` says what kept the others."""
    if ports.probe is None:
        return found
    began = next_ask = ports.clock()
    sent: dict[str, list[Sent]] = {}
    while unknown := missing(found):
        now = ports.clock()
        if now - began >= GIVE_UP:
            break
        if now >= next_ask:
            for interface in unknown:
                sent.setdefault(interface.name, []).append(_ask(interface, ports.probe))
            next_ask = now + ASK_EVERY
        ports.sleep(LOOK_EVERY)
        try:
            found = _with_routers(found, ports.scan())
        except ScanError:
            continue  # this look failed: the next one may not

    def told(interface: Interface) -> Interface:
        tries = sent.get(interface.name)
        return replace(interface, why=_why(interface, tries)) if tries and interface.mac is None else interface

    return Scan(tuple(told(i) for i in found.interfaces))
