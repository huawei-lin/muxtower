"""This machine's LANs, read with what the system has (no new dependency): each Ethernet-class interface (Wi-Fi
included) with its private IPv4 addresses, the router on it and that router's MAC address.

Linux: `ip -o addr show`, /proc/net/route, /proc/net/arp and /sys/class/net/<if>/type. macOS: `ifconfig -a`,
`netstat -rn -f inet` and `arp -n <router>`. Commands run under LC_ALL=C with a short timeout. Blocking: callers
run it in a thread."""

import ipaddress
import logging
import os
import re
import socket
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from ipaddress import IPv4Address, IPv4Interface
from pathlib import Path

from muxtower.lan import VIRTUAL
from muxtower.lan.networks import Network, mac_address, rfc1918

logger = logging.getLogger("muxtower.lan")
TIMEOUT = 3.0
ARPHRD_ETHER = "1"  # /sys/class/net/<if>/type of Ethernet and Wi-Fi


class ScanError(Exception):
    """The interfaces could not be read: the caller fails closed."""


Run = Callable[[list[str]], str]
Read = Callable[[str], str]


def run_command(argv: list[str]) -> str:
    env = {**os.environ, "LC_ALL": "C", "LANG": "C"}
    try:
        return subprocess.run(  # noqa: S603 - fixed argv, never a shell
            argv, capture_output=True, text=True, check=True, timeout=TIMEOUT, env=env
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ScanError(f"cannot run {argv[0]}: {type(exc).__name__}") from exc


def read_file(path: str) -> str:
    try:
        return Path(path).read_text()
    except OSError as exc:
        raise ScanError(f"cannot read {path}") from exc


@dataclass(frozen=True)
class Interface:
    name: str
    ethernet: bool
    addresses: tuple[IPv4Interface, ...]  # private (RFC 1918) only
    gateway: IPv4Address | None = None
    mac: str | None = None  # the gateway's

    @property
    def usable(self) -> bool:
        """An interface whose addresses may serve a LAN: Ethernet-class, and no bridge, tunnel or VM's."""
        return self.ethernet and not self.name.startswith(VIRTUAL)

    def networks(self) -> list[tuple[str, Network]]:
        return [
            (str(a.ip), Network(a.network, self.gateway, self.mac if self.gateway else None)) for a in self.addresses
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


def linux_arp(table: str) -> dict[tuple[str, str], str]:
    """/proc/net/arp: (address, interface) → MAC address, complete entries only (flags 0x0 is incomplete)."""
    found = {}
    for line in table.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 6:
            continue
        try:
            complete = int(fields[2], 16) & 0x2
        except ValueError:
            continue
        if complete and (mac := mac_address(fields[3])):
            found[(fields[0], fields[5])] = mac
    return found


def scan_linux(run: Run = run_command, read: Read = read_file) -> Scan:
    addresses = linux_addresses(run(["ip", "-o", "addr", "show"]))
    gateways = linux_gateways(read("/proc/net/route"))
    try:
        arp = linux_arp(read("/proc/net/arp"))
    except ScanError:
        arp = {}  # no router identified: nothing opens, nothing bound closes for it
    interfaces = []
    for name, found in addresses.items():
        try:
            ethernet = read(f"/sys/class/net/{name}/type").strip() == ARPHRD_ETHER
        except ScanError:
            ethernet = False
        gateway = gateways.get(name)
        mac = arp.get((str(gateway), name)) if gateway else None
        interfaces.append(Interface(name, ethernet, tuple(found), gateway, mac))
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


def mac_arp(output: str) -> str | None:
    """`arp -n <address>`: "? (192.168.77.1) at 2:0:5e:0:53:1 on en0 ifscope [ethernet]"; "(incomplete)" or
    "no entry" is none."""
    fields = output.split()
    if "at" not in fields:
        return None
    index = fields.index("at")
    return mac_address(fields[index + 1]) if index + 1 < len(fields) else None


def scan_macos(run: Run = run_command) -> Scan:
    found = mac_interfaces(run(["/sbin/ifconfig", "-a"]))
    gateways = mac_gateways(run(["/usr/sbin/netstat", "-rn", "-f", "inet"]))
    interfaces = []
    for name, (ethernet, addresses) in found.items():
        if not addresses:
            continue
        gateway = gateways.get(name)
        mac = None
        if gateway is not None and ethernet:
            try:
                mac = mac_arp(run(["/usr/sbin/arp", "-n", str(gateway)]))
            except ScanError:
                mac = None
        interfaces.append(Interface(name, ethernet, tuple(addresses), gateway, mac))
    return Scan(tuple(interfaces))


def scan(platform: str = sys.platform, run: Run = run_command, read: Read = read_file) -> Scan:
    return scan_macos(run) if platform == "darwin" else scan_linux(run, read)


def probe_router(gateway: IPv4Address, source: IPv4Address) -> None:
    """One UDP datagram to the router's discard port (9), sent from the interface's own address: the kernel
    resolves the router's MAC address to send it, so the ARP table has it to read. Nothing answers it."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((str(source), 0))
            sock.sendto(b"", (str(gateway), 9))
    except OSError as exc:  # the ARP table then still lacks it: the caller says the router is not identified
        logger.debug("router probe from %s failed: %s", source, exc.strerror or exc)
