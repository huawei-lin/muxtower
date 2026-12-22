"""Which addresses LAN mode listens on, from one scan and the config: a pure function, so every rule is a test.

Only RFC 1918 IPv4 addresses of Ethernet-class interfaces that are no bridge, tunnel or VM's (`Interface.usable`),
never a wildcard, loopback, link-local, CGNAT, public or IPv6 address. In approved mode only on an approved
network: an address range approved wherever it is met, or a subnet and router, and that router's MAC address when
the approval has one. A different MAC address
closes it. One that cannot be read (or no router seen: a VPN can hide it) opens nothing until it was asked for a
while (`waited`), and closes nothing that stayed bound since it was known: an idle machine's ARP entry expires."""

from dataclasses import dataclass, field
from ipaddress import IPv4Address

from muxtower.lan import ALL_IPV4
from muxtower.lan.config import LanConfig, Mode
from muxtower.lan.networks import Network, by_range, rfc1918
from muxtower.lan.router import Unknown
from muxtower.lan.scan import Scan

ROUTER_CHANGED = "router changed on {network}: run `muxtower expose lan` to approve it"
WILDCARD_NOTE = "approved mode has no effect while 0.0.0.0 is listened on: run `muxtower expose lan` to remove it"


@dataclass(frozen=True)
class Place:
    """An address of this machine on a network it is on now."""

    address: str
    interface: str
    network: Network
    why: Unknown | None = None  # why its router's MAC address is not known


@dataclass
class Plan:
    open: dict[str, Place] = field(default_factory=dict)
    unapproved: list[Place] = field(default_factory=list)  # networks here that are not approved
    unidentified: list[Place] = field(default_factory=list)  # approved place, router not confirmed now
    confirmed: set[str] = field(default_factory=set)  # addresses on a network just as approved
    refuted: set[str] = field(default_factory=set)  # approved place, another router's MAC address
    notes: list[str] = field(default_factory=list)


def places(scan: Scan) -> list[Place]:
    found = []
    for interface in scan.usable():
        for address, network in interface.networks():
            if rfc1918(address) is not None:
                found.append(Place(address, interface.name, network, interface.why))
    return found


def _approved(place: Place, approved: tuple[Network, ...], trusted: set[str], plan: Plan) -> bool:
    """`trusted`: addresses served although their router is not confirmed now."""
    network = place.network
    if by_range(network, approved):
        return True  # `confirmed` says nothing of it: without the range, its router decides anew
    if network.gateway is None and Network(network.subnet, None) in approved:
        plan.confirmed.add(place.address)
        return True
    here = [
        entry for entry in approved
        if entry.gateway is not None and entry.subnet == network.subnet and network.gateway in (None, entry.gateway)
    ]  # fmt: skip
    if not here:
        plan.unapproved.append(place)
        return False
    if network.gateway is not None:
        if any(entry.mac is None or entry.mac == network.mac for entry in here):
            plan.confirmed.add(place.address)
            return True
        if network.mac is not None:
            plan.refuted.add(place.address)
            plan.notes.append(ROUTER_CHANGED.format(network=f"{network.subnet} via {network.gateway}"))
            return False
    plan.unidentified.append(place)
    return place.address in trusted


def plan(scan: Scan, config: LanConfig, covered: set[str], bound: set[str], waited: set[str] | None = None) -> Plan:
    """`covered`: what the primary and fixed listeners hold (0.0.0.0: every IPv4 address). `bound`: what LAN mode
    has held continuously since its network was last confirmed. `waited`: addresses whose router was asked for long
    enough without an answer."""
    result = Plan()
    if config.mode is None:
        return result
    wildcard = ALL_IPV4 in covered
    if wildcard and config.wildcard and config.mode is Mode.APPROVED:
        result.notes.append(WILDCARD_NOTE)
    for place in places(scan):
        if wildcard or place.address in covered:  # first: whatever its router, there is nothing to open or to explain
            continue
        if config.mode is Mode.APPROVED and not _approved(place, config.networks, bound | (waited or set()), result):
            continue
        result.open[place.address] = place
    return result


def bindable(address: str) -> bool:
    """The last check before a bind, apart from the planner: an RFC 1918 IPv4 address, never a wildcard."""
    ip = rfc1918(address)
    return ip is not None and ip != IPv4Address(ALL_IPV4)
