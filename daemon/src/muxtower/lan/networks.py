"""What a LAN is to muxtower: a private IPv4 subnet, the router (default gateway) on it and that router's MAC
address when it could be read. Two networks alike in what is known are one: an approval is no stronger than that."""

import ipaddress
import re
from collections.abc import Iterable
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network

RFC1918 = tuple(ipaddress.IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_MAC = re.compile(r"^[0-9a-f]{1,2}(:[0-9a-f]{1,2}){5}$")
NO_MAC = "00:00:00:00:00:00"
HIDDEN_MAC = "02:00:00:00:00:00"


def rfc1918(address: object) -> IPv4Address | None:
    """The address when it is a private IPv4 address (RFC 1918), else None: never loopback, link-local, CGNAT,
    public or a wildcard."""
    try:
        ip = ipaddress.IPv4Address(str(address))
    except ValueError:
        return None
    return ip if any(ip in network for network in RFC1918) else None


def mac_address(text: str | None) -> str | None:
    """A MAC address in one canonical form (lower case, two digits a part: macOS writes 2:0:5e:0:53:1), or None
    when it is no address, the all-zero one of an incomplete ARP entry, or the one macOS shows in place of an
    address it keeps from a program, which would match any router."""
    if not text:
        return None
    value = text.strip().lower()
    if not _MAC.match(value):
        return None
    canonical = ":".join(part.zfill(2) for part in value.split(":"))
    return None if canonical in (NO_MAC, HIDDEN_MAC) else canonical


@dataclass(frozen=True)
class Network:
    subnet: IPv4Network
    gateway: IPv4Address | None  # None: a network without a router (a cable between two machines)
    mac: str | None = None  # the router's; None while it is not known
    anywhere: bool = False  # an approval of the address range, wherever it is met and whatever the router

    def __str__(self) -> str:
        if self.anywhere:
            return f"{self.subnet} via any"
        if self.gateway is None:
            return f"{self.subnet} via none"
        return f"{self.subnet} via {self.gateway}" + (f" at {self.mac}" if self.mac else "")

    def same_place(self, other: "Network") -> bool:
        """The same subnet and router address; the router's MAC decides whether it is the same router."""
        return self.subnet == other.subnet and self.gateway == other.gateway


def parse_network(text: object) -> Network | None:
    """An approved network as the config writes it: "192.168.77.0/24 via 192.168.77.1 at 02:00:5e:00:53:01",
    without "at …" when the router's MAC address could not be read, "10.9.0.0/24 via none", or "… via any" for
    the address range wherever it is met. None for anything else."""
    if not isinstance(text, str):
        return None
    parts = text.split()
    if len(parts) not in (3, 5) or parts[1] != "via":
        return None
    try:
        subnet = ipaddress.IPv4Network(parts[0], strict=True)
    except ValueError:
        return None
    if subnet.prefixlen < 8 or not any(subnet.subnet_of(private) for private in RFC1918):
        return None
    if parts[2] in ("none", "any"):
        return Network(subnet, None, anywhere=parts[2] == "any") if len(parts) == 3 else None
    gateway = rfc1918(parts[2])
    if gateway is None or gateway not in subnet:
        return None
    if len(parts) == 3:
        return Network(subnet, gateway)
    if parts[3] != "at":
        return None
    mac = mac_address(parts[4])
    return Network(subnet, gateway, mac) if mac else None


def by_range(network: Network, approved: Iterable[Network]) -> bool:
    """This network's address range is approved wherever it is met: its router does not matter."""
    return any(entry.anywhere and entry.subnet == network.subnet for entry in approved)
