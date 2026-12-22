"""Which fixed listeners (`extra_hosts`) LAN mode takes over as `muxtower expose lan` turns it on: only an
address it serves itself now (private IPv4, on an Ethernet-class interface that is no tunnel, present, on a
network it serves with its router confirmed as approved). Every other one stays fixed; approved mode removes
0.0.0.0, which serves every network and so cannot be limited by approval."""

from muxtower.lan import ALL_IPV4
from muxtower.lan.config import Mode
from muxtower.lan.networks import Network, by_range
from muxtower.lan.scan import Scan


def approves(network: Network, approved: list[Network]) -> bool:
    if by_range(network, approved):
        return True
    if network.gateway is None:
        return Network(network.subnet, None) in approved
    return any(entry.same_place(network) and entry.mac in (None, network.mac) for entry in approved)


def takeover(extra: tuple[str, ...], mode: Mode, found: Scan, approved: list[Network]) -> tuple[list[str], list[str]]:
    """Which fixed listeners stay, and what the owner must know of a listener on every interface."""
    kept: list[str] = []
    said: list[str] = []
    served = {
        address
        for interface in found.usable()
        for address, network in interface.networks()
        if mode is Mode.PRIVATE or approves(network, approved)
    }
    for entry in extra:
        if entry != ALL_IPV4:
            kept += [] if entry in served else [entry]
        elif mode is Mode.APPROVED:
            said.append("Restart muxtower: its old listener on every network (0.0.0.0) is open until then.")
        else:
            said.append("Warning: muxtower still listens on every IPv4 interface (0.0.0.0), public ones too.")
            kept.append(entry)
    return kept, said
