"""Which fixed listeners (`extra_hosts`) LAN mode takes over as `muxtower expose lan` turns it on: only an
address it would serve itself now (private IPv4, on an Ethernet-class interface that is no tunnel, present, on a
network it serves). Every other one stays fixed, said with why; approved mode removes 0.0.0.0, which serves every
network and so cannot be limited by approval."""

from muxtower.lan import ALL_IPV4
from muxtower.lan.config import Mode
from muxtower.lan.networks import Network
from muxtower.lan.scan import Scan


def approves(network: Network, approved: list[Network]) -> bool:
    if network.gateway is None:
        return Network(network.subnet, None) in approved
    return any(entry.same_place(network) and entry.mac == network.mac for entry in approved)


def takeover(extra: tuple[str, ...], mode: Mode, found: Scan, approved: list[Network]) -> tuple[list[str], list[str]]:
    """Which fixed listeners LAN mode takes over now (removed from extra_hosts), and what is said of each."""
    kept: list[str] = []
    said: list[str] = []
    by_address = {str(a.ip): i for i in found.interfaces for a in i.addresses}
    for entry in extra:
        if entry == ALL_IPV4:
            if mode is Mode.APPROVED:
                said.append(
                    "Removed the 0.0.0.0 listener: it served every network, which approval cannot limit. "
                    "Restart muxtower to close it."
                )
                continue
            said.append("Warning: muxtower still listens on every IPv4 interface (0.0.0.0), public ones too.")
            kept.append(entry)
            continue
        interface = by_address.get(entry)
        reason = None
        if ":" in entry:
            reason = "IPv6 stays a fixed listener"
        elif interface is None:
            reason = "not on this machine now"
        elif not interface.usable:
            reason = f"on {interface.name}, a tunnel, bridge or other non-Ethernet interface"
        else:
            network = next(n for a, n in interface.networks() if a == entry)
            if mode is Mode.APPROVED and not approves(network, approved):
                reason = "its network is not approved"
        if reason:
            kept.append(entry)
            served = ", served as before" if interface else ""
            said.append(f"{entry} kept as a fixed listener{served}: {reason}.")
        else:
            said.append(f"{entry} is no fixed listener any more: LAN mode serves it and follows the network.")
    return kept, said
