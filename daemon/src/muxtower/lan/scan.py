"""This machine's LANs, read with what the system has (no new dependency): each Ethernet-class interface (Wi-Fi
included) with its private IPv4 addresses, the router on it and that router's MAC address.

Linux: `ip -o addr show`, /proc/net/route, /proc/net/arp and /sys/class/net/<if>/type. macOS: `ifconfig -a`,
`netstat -rn -f inet` and `arp -n <router>`, then `scutil` when `arp` tells no MAC address; none of them sends
anything. Commands run under LC_ALL=C with a short timeout. Blocking: callers run it in a thread."""

import ipaddress
import re
import sys
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv4Interface

from muxtower.lan import VIRTUAL
from muxtower.lan.commands import Read, Run, ScanError, read_file, run_command
from muxtower.lan.networks import Network, rfc1918
from muxtower.lan.router import Lookup, Unknown, find, linux_router, mac_router
from muxtower.lan.services import Services

ARPHRD_ETHER = "1"  # /sys/class/net/<if>/type of Ethernet and Wi-Fi


@dataclass(frozen=True)
class Interface:
    name: str
    ethernet: bool
    addresses: tuple[IPv4Interface, ...]  # private (RFC 1918) only
    gateway: IPv4Address | None = None
    mac: str | None = None  # the gateway's
    why: Unknown | None = None  # why the gateway's MAC address is not known

    @property
    def usable(self) -> bool:
        """An interface whose addresses may serve a LAN: Ethernet-class, and no bridge, tunnel or VM's."""
        return self.ethernet and not self.name.startswith(VIRTUAL)

    def networks(self) -> list[tuple[str, Network]]:
        """Each address with its network; a router outside that network (a second address beside the router's own
        network) is none of its."""
        return [
            (
                str(a.ip),
                Network(a.network, self.gateway, self.mac)
                if self.gateway is not None and self.gateway in a.network
                else Network(a.network, None),
            )
            for a in self.addresses
        ]


@dataclass(frozen=True)
class Scan:
    interfaces: tuple[Interface, ...] = field(default_factory=tuple)

    def usable(self) -> list[Interface]:
        return [i for i in self.interfaces if i.usable]


def _private(address: str, prefix: int) -> IPv4Interface | None:
    if rfc1918(address) is None:
        return None
    try:
        return ipaddress.IPv4Interface(f"{address}/{prefix}")
    except ValueError:
        return None


# --- Linux ---------------------------------------------------------------------------------------------------


def linux_addresses(output: str) -> dict[str, list[IPv4Interface]]:
    """`ip -o addr show`: one line per address ("2: eth0    inet 192.168.77.20/24 brd … scope global eth0")."""
    found: dict[str, list[IPv4Interface]] = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 4 or fields[2] != "inet":
            continue
        name = fields[1].rstrip(":").split("@")[0]
        address, _, prefix = fields[3].partition("/")
        if prefix.isdigit() and (interface := _private(address, int(prefix))):
            found.setdefault(name, []).append(interface)
    return found


def linux_gateways(route: str) -> dict[str, IPv4Address]:
    """/proc/net/route's default routes: the first (lowest metric) router of each interface."""
    found: dict[str, tuple[int, IPv4Address]] = {}
    for line in route.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 8 or fields[1] != "00000000" or fields[7] != "00000000":
            continue
        try:
            flags, metric = int(fields[3], 16), int(fields[6])
            gateway = IPv4Address(bytes.fromhex(fields[2])[::-1])
        except ValueError:
            continue
        if flags & 0x3 != 0x3:  # RTF_UP | RTF_GATEWAY
            continue
        if fields[0] not in found or metric < found[fields[0]][0]:
            found[fields[0]] = (metric, gateway)
    return {name: gateway for name, (_, gateway) in found.items()}


def scan_linux(run: Run = run_command, read: Read = read_file) -> Scan:
    addresses = linux_addresses(run(["ip", "-o", "addr", "show"]))
    gateways = linux_gateways(read("/proc/net/route"))
    arp = linux_router(read)
    interfaces = []
    for name, found in addresses.items():
        try:
            ethernet = read(f"/sys/class/net/{name}/type").strip() == ARPHRD_ETHER
        except ScanError:
            ethernet = False
        gateway = gateways.get(name)
        router = Lookup()
        if gateway is not None:
            router = Lookup(why=arp) if isinstance(arp, Unknown) else find(arp, gateway, name)
        interfaces.append(Interface(name, ethernet, tuple(found), gateway, router.mac, router.why))
    return Scan(tuple(interfaces))


# --- macOS ---------------------------------------------------------------------------------------------------

_NETMASK = re.compile(r"^0x[0-9a-f]{8}$")


def mac_interfaces(output: str) -> dict[str, tuple[bool, list[IPv4Interface]]]:
    """`ifconfig -a`: an interface heading, then indented lines; an `ether` line marks an Ethernet-class one."""
    found: dict[str, tuple[bool, list[IPv4Interface]]] = {}
    name = ""
    for line in output.splitlines():
        fields = line.split()
        if not fields:
            continue
        if not line[0].isspace():
            name = fields[0].rstrip(":")
            found[name] = (False, [])
        elif name and fields[0] == "ether":
            found[name] = (True, found[name][1])
        elif name and fields[0] == "inet" and "netmask" in fields[:-1]:
            mask = fields[fields.index("netmask") + 1].lower()  # after "--> peer" on a point-to-point link
            if _NETMASK.match(mask) and (interface := _private(fields[1], bin(int(mask, 16)).count("1"))):
                found[name][1].append(interface)
    return found


def mac_gateways(output: str) -> dict[str, IPv4Address]:
    """`netstat -rn -f inet`: the `default` lines whose gateway is an address (a VPN's is link#N), per interface."""
    found: dict[str, IPv4Address] = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 4 or fields[0] != "default":
            continue
        try:
            gateway = IPv4Address(fields[1])
        except ValueError:
            continue
        found.setdefault(fields[3], gateway)
    return found


def scan_macos(run: Run = run_command) -> Scan:
    found = mac_interfaces(run(["/sbin/ifconfig", "-a"]))
    gateways = mac_gateways(run(["/usr/sbin/netstat", "-rn", "-f", "inet"]))
    services = Services(run)
    interfaces = []
    for name, (ethernet, addresses) in found.items():
        if not addresses:
            continue
        gateway = gateways.get(name)
        router = Lookup()
        if gateway is not None and ethernet:
            router = mac_router(gateway, name, tuple(a.ip for a in addresses), run, services)
        interfaces.append(Interface(name, ethernet, tuple(addresses), gateway, router.mac, router.why))
    return Scan(tuple(interfaces))


def scan(platform: str | None = None, run: Run = run_command, read: Read = read_file) -> Scan:
    return scan_macos(run) if (platform or sys.platform) == "darwin" else scan_linux(run, read)
