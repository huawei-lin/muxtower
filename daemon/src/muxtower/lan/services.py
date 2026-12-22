"""The router's MAC address as macOS's own network configuration has it (`scutil`), for when `arp` tells none.

macOS 27 keeps the ARP table from some programs: `arp` run by one says "no entry" for a router that the same command
in Terminal shows. The system notes the router's address with each network service as it joins the network, for any
program to read. Reading it sends nothing and needs no permission. Only the services' IPv4 entries are read, never
the Wi-Fi ones, and what they say is not logged. `scutil` exits 0 whatever it found: its answer is judged by content,
and one that cannot be read is an unknown MAC address, not a failed scan."""

from dataclasses import dataclass
from ipaddress import IPv4Address

from muxtower.lan.commands import Run, ScanError
from muxtower.lan.networks import mac_address

SCUTIL = ["/usr/sbin/scutil"]
SHOW = "show State:/Network/Service/[^/]+/IPv4 pattern\n"

Value = str | dict[str, "Value"]


@dataclass(frozen=True)
class Service:
    interface: str
    addresses: tuple[str, ...]  # this machine's
    router: str
    mac: str | None  # the router's; None: not one


def _tree(output: str) -> dict[str, Value]:
    """`scutil`'s print of a value: "key : value" lines, and "key : <dictionary> {" (or <array>) up to its "}".
    Raises ValueError when the braces do not match."""
    root: dict[str, Value] = {}
    open_ones = [root]
    for line in output.splitlines():
        text = line.strip()
        if text == "}":
            open_ones.pop()
            if not open_ones:
                raise ValueError("unmatched }")
            continue
        key, _, value = text.partition(" : ")
        if not text.endswith("> {"):
            open_ones[-1][key] = value
            continue
        inner: dict[str, Value] = {}
        open_ones[-1][key] = inner
        open_ones.append(inner)
    if len(open_ones) != 1:
        raise ValueError("unmatched {")
    return root


def parse(output: str) -> list[Service]:
    """The services that name a router the system resolved. Raises ValueError."""
    found = []
    for listed in _tree(output).values():
        for service in listed.values() if isinstance(listed, dict) else ():
            if not isinstance(service, dict):
                continue
            interface, router = service.get("InterfaceName"), service.get("ARPResolvedIPAddress")
            addresses, mac = service.get("Addresses"), service.get("ARPResolvedHardwareAddress")
            if isinstance(interface, str) and isinstance(router, str) and isinstance(addresses, dict):
                own = tuple(a for a in addresses.values() if isinstance(a, str))
                found.append(Service(interface, own, router, mac_address(mac) if isinstance(mac, str) else None))
    return found


class Services:
    """One scan's look at the configuration: read when first asked for, and once."""

    def __init__(self, run: Run) -> None:
        self._run = run
        self._found: list[Service] | None = None

    def router(self, gateway: IPv4Address, interface: str, own: tuple[IPv4Address, ...]) -> str | None:
        """The MAC address of the router, from a service that has this interface, this router and one of this
        machine's addresses there. Several that differ tell none: there is no knowing which is right."""
        if self._found is None:
            self._found = self._read()
        mine = {str(address) for address in own}
        macs = {
            s.mac for s in self._found
            if s.interface == interface and s.router == str(gateway) and mine & set(s.addresses)
        }  # fmt: skip
        return macs.pop() if len(macs) == 1 else None

    def _read(self) -> list[Service]:
        try:
            return parse(self._run(SCUTIL, SHOW))
        except (ScanError, ValueError):
            return []
