"""LAN mode as this machine stands now, for `muxtower expose` and `muxtower pair`: what it serves, under which
name, on which of the networks here."""

import socket
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from muxtower.config import Settings, config_path
from muxtower.lan import ALL_IPV4, http_url
from muxtower.lan.commands import ScanError
from muxtower.lan.config import ConfigUnreadable, LanConfig, Mode, read
from muxtower.lan.identify import Ports, identify
from muxtower.lan.name import local_name
from muxtower.lan.networks import Network, by_range
from muxtower.lan.plan import Place, Plan, places, plan
from muxtower.lan.scan import Scan, scan

CAVEAT = (
    "Plain HTTP: no installable app or push. Tokens travel unencrypted. "
    "Avoid shared Wi-Fi; use `muxtower expose tailscale` for HTTPS."
)
NO_NAME = (
    "No .local name found for this machine, so the address above changes with the network, and a pairing with "
    "it breaks then. Install avahi-daemon (or turn on mDNS in systemd-resolved), or set one: "
    "`muxtower expose lan --name <name>`."
)


def config_file(settings: Settings) -> Path:
    return settings.config_file or config_path()


@dataclass
class LanView:
    """LAN mode as this machine stands now: what it serves, under which name."""

    config: LanConfig
    port: int
    here: list[Place] = field(default_factory=list)
    plan: Plan = field(default_factory=Plan)
    name: str | None = None

    def ip_urls(self) -> list[str]:
        return [http_url(address, self.port) for address in sorted(self.plan.open)]

    @property
    def name_url(self) -> str | None:
        return f"http://{self.name}:{self.port}" if self.name and self.plan.open else None

    @property
    def base(self) -> str | None:
        """What a pairing over the LAN should open: the .local name, else the first address."""
        return self.name_url or next(iter(self.ip_urls()), None)


def covered(settings: Settings, extra_hosts: tuple[str, ...] | list[str]) -> set[str]:
    return {settings.host, *extra_hosts}


def router_ports() -> Ports:
    return Ports()


def identified(found: Scan, approved: Iterable[Network]) -> Scan:
    """The scan with its routers' MAC addresses, asked for when the ARP table lacks one (about 3 seconds at most; on
    macOS nothing is asked). Where only approved address ranges are, the router does not matter and is not asked for."""
    approved = list(approved)
    asked = [i for i in found.interfaces if not all(by_range(n, approved) for _, n in i.networks())]
    if not asked:
        return found
    told = {i.name: i for i in identify(Scan(tuple(asked)), router_ports()).interfaces}
    return Scan(tuple(told.get(i.name, i) for i in found.interfaces))


def serving(found: Scan, config: LanConfig, covered: set[str]) -> Plan:
    """What the daemon serves here, or will within seconds: it serves an approved network whose router it cannot
    confirm too, once it has asked for a while."""
    return plan(found, config, covered, set(), {place.address for place in places(found)})


def _mode_line(config: LanConfig) -> str:
    if config.mode is Mode.APPROVED:
        return "LAN mode: only networks you approved"
    return "LAN mode: every network (`muxtower expose lan --this-network` limits it)"


def lan_view(settings: Settings, config: LanConfig | None = None) -> LanView:
    """Raises ConfigUnreadable, ScanError."""
    config = config if config is not None else read(config_file(settings))
    view = LanView(config, settings.port)
    if config.mode is None:
        return view
    found = scan()
    if config.mode is Mode.APPROVED:
        found = identified(found, config.networks)
    view.here = places(found)
    view.plan = serving(found, config, covered(settings, config.extra_hosts))
    view.name = config.name or local_name()
    return view


def _listening(address: str, port: int) -> str:
    """Said after an address. Not on macOS: a connection to a local address may raise the Local Network prompt."""
    if sys.platform == "darwin":
        return ""
    try:
        with socket.create_connection((address, port), timeout=0.5):
            return " (listening)"
    except OSError:
        return " (not listening yet)"


def _fixed(address: str, settings: Settings, config: LanConfig) -> str | None:
    """What serves an address outside LAN mode, by the config alone: the daemon binds these only as it starts."""
    held = {address, ALL_IPV4}
    key = "host" if settings.host in held else "extra_hosts" if held & set(config.extra_hosts) else None
    if key is None:
        return None
    return f"served by a fixed listener ({key}), not by LAN mode (after a restart, if you just added it)"


def lan_status(settings: Settings) -> list[str]:
    """`muxtower expose`'s LAN lines."""
    try:
        view = lan_view(settings)
    except (ConfigUnreadable, ScanError) as exc:
        return [f"LAN mode: unknown ({exc})"]
    config = view.config
    if config.mode is None:
        return ["LAN mode: off (`muxtower expose lan` turns it on)"]
    approved = [f"{n.subnet} (any router)" if n.anywhere else str(n) for n in config.networks]
    lines = [
        _mode_line(config),
        f"LAN name: {view.name or 'none found'}",
        f"Approved networks: {', '.join(approved) or 'none'}",
    ]
    unapproved = {p.address for p in view.plan.unapproved}
    unidentified = {p.address for p in view.plan.unidentified}
    for place in view.here:
        state = (
            "served" if place.address in view.plan.open
            else fixed if (fixed := _fixed(place.address, settings, config))
            else "not approved" if place.address in unapproved
            else "not served"
        )  # fmt: skip
        if place.address in unidentified:
            state += f", router not confirmed ({place.why})" if place.why else ", router not confirmed"
        lines.append(f"Here: {place.network} on {place.interface} ({place.address}): {state}")
    for address in sorted(view.plan.open):
        lines.append(f"LAN: {http_url(address, settings.port)}{_listening(address, settings.port)}")
    if view.name_url:
        lines.append(f"LAN name URL: {view.name_url}")
    lines += [f"note: {note}" for note in view.plan.notes]
    return lines
