"""`muxtower expose lan`: LAN mode, which serves the daemon on this machine's private addresses and follows the
network (`lan/`), on networks the owner approved or on any private network.

It writes the config file only (`lan`, `lan_networks`, `lan_name`, and extra_hosts when it moves a fixed
listener over), in one atomic write; a running daemon reads it again within seconds. The command's token gets
no new power: nothing here goes through the API."""

import argparse
import sys
import time
from collections.abc import Callable
from ipaddress import IPv4Address
from pathlib import Path

from muxtower.cli.client import LocalDaemon
from muxtower.cli.config_file import Value, write_keys
from muxtower.cli.lan_fixed import takeover
from muxtower.cli.lan_view import CAVEAT, NO_NAME, LanView, config_file, covered
from muxtower.config import Settings
from muxtower.lan import ALL_IPV4
from muxtower.lan.config import (
    MODE_KEY,
    NAME_KEY,
    NETWORKS_KEY,
    ConfigUnreadable,
    LanConfig,
    Mode,
    host_name,
    read,
)
from muxtower.lan.name import local_name
from muxtower.lan.networks import Network, parse_network
from muxtower.lan.plan import Place, places, plan
from muxtower.lan.scan import ScanError, probe_router, scan

PROBE_WAIT = (0.25, 0.25, 0.25, 0.25)  # up to a second for the router's MAC address to come in


# --- expose lan ----------------------------------------------------------------------------------------------


def _ask(question: str, ask: Callable[[str], str]) -> str:
    try:
        return ask(question).strip().lower()
    except EOFError:
        return ""


def _ask_mode(here: list[Place], ask: Callable[[str], str]) -> Mode:
    routed = sorted({f"{p.network.subnet} via {p.network.gateway}" for p in here if p.network.gateway})
    print("LAN serves muxtower on this machine's private addresses over plain HTTP and follows network changes.")
    print("Which networks?")
    print(f"  1. Only networks I approve (recommended). Approved now: {', '.join(routed) or 'none here yet'}")
    print("  2. Any private network, cafés and hotels too: anyone on them can reach muxtower")
    return Mode.PRIVATE if _ask("Choice [1]: ", ask) == "2" else Mode.APPROVED


def _identified(place: Place) -> Network:
    """The place's network with its router's MAC address, asking the kernel for it once if the ARP table lacks
    it (one datagram to the router's discard port, from this interface's address)."""
    network = place.network
    if network.gateway is None or network.mac is not None:
        return network
    probe_router(network.gateway, IPv4Address(place.address))
    for pause in PROBE_WAIT:
        time.sleep(pause)
        try:
            again = next((p for p in places(scan()) if p.address == place.address), None)
        except ScanError:
            return network
        if again is not None and again.network.same_place(network) and again.network.mac:
            return again.network
    return network


def _off(file: Path, settings: Settings) -> int:
    if not write_keys(file, {MODE_KEY: None, NETWORKS_KEY: None, NAME_KEY: None, "extra_hosts": None}):
        return 1
    print("LAN is off: approved networks forgotten, fixed listeners removed.")
    if settings.extra_hosts:
        print("Restart muxtower to close the fixed listeners.")
    return 0


def _forget(file: Path, current: LanConfig, here: list[Place], changes: dict[str, Value]) -> int:
    def is_here(entry: Network) -> bool:
        return any(entry.same_place(p.network) or (entry.gateway is None and entry.subnet == p.network.subnet)
                   for p in here)  # fmt: skip

    gone = [n for n in current.networks if is_here(n)]
    kept = [str(n) for n in current.networks if not is_here(n)]
    if not write_keys(file, {NETWORKS_KEY: kept or None, **changes}):
        return 1
    for network in gone:
        print(f"No longer approved: {network}")
    if not gone:
        print("No network this machine is on now was approved.")
    return 0


def _approve(
    here: list[Place], approved: list[Network], extra_cidrs: list[str], interactive: bool, ask: Callable[[str], str]
) -> tuple[list[Network], list[str]] | None:
    said: list[str] = []
    seen: set[tuple[object, object]] = set()
    for place in here:
        network = place.network
        if (network.subnet, network.gateway) in seen:
            continue
        seen.add((network.subnet, network.gateway))
        if network.gateway is None:
            cidr = str(network.subnet)
            warning = f"{cidr} has no router: it would be identified only by its address range"
            yes = cidr in extra_cidrs or (interactive and _ask(f"{warning}. Approve it? [y/N] ", ask) == "y")
            if not yes:
                said.append(f"{warning}: not approved. `muxtower expose lan --no-router-network {cidr}` approves it.")
                continue
            entry = Network(network.subnet, None)
        else:
            entry = _identified(place)
            if entry.mac is None:
                said.append(
                    f"Router not identified on {network.subnet} via {network.gateway}: not approved. "
                    "Run `muxtower expose lan` again in a moment."
                )
                continue
        if entry in approved:
            said.append(f"Already approved: {entry}")
            continue
        # Added beside any approval at the same address: with factory-default subnets, approving a café there
        # must not un-approve home. `--forget` removes what is no longer wanted.
        others = [n for n in approved if n.same_place(entry)]
        approved = [*approved, entry]
        said.append(f"Approved {entry}" + (f" (another router at the same address as {others[0]})" if others else ""))
    for cidr in extra_cidrs:
        entry_or_none = parse_network(f"{cidr} via none")
        if entry_or_none is None:
            print(f"{cidr}: not a private IPv4 network (e.g. 10.9.0.0/24)", file=sys.stderr)
            return None
        if entry_or_none not in approved:
            approved.append(entry_or_none)
            said.append(f"Approved {entry_or_none} (no router: known only by its address range)")
    return approved, said


def cmd_lan(
    args: argparse.Namespace,
    daemon: LocalDaemon,
    interactive: bool | None = None,
    ask: Callable[[str], str] = input,
) -> int:
    settings = daemon.settings
    file = config_file(settings)
    try:
        current = read(file)
    except ConfigUnreadable as exc:
        print(f"{exc}: fix it first", file=sys.stderr)
        return 1
    if args.off:
        return _off(file, settings)
    changes: dict[str, Value] = {}
    if args.name is not None:
        name = host_name(args.name) if args.name else None
        if args.name and name is None:
            print(f"{args.name}: not a host name", file=sys.stderr)
            return 1
        changes[NAME_KEY] = name
    try:
        found = scan()
    except ScanError as exc:
        print(f"Cannot read this machine's networks: {exc}", file=sys.stderr)
        return 1
    here = places(found)
    if args.forget:
        return _forget(file, current, here, changes)
    interactive = sys.stdin.isatty() if interactive is None else interactive
    if args.any_private:
        mode = Mode.PRIVATE
    elif args.approved:
        mode = Mode.APPROVED
    elif current.mode is not None:
        mode = current.mode
    elif interactive:
        mode = _ask_mode(here, ask)
    else:
        mode = Mode.APPROVED
    if mode is Mode.APPROVED and settings.host == ALL_IPV4:
        print(
            "host = 0.0.0.0 listens on every interface: approving networks would have no effect. "
            "Set host to 127.0.0.1 first.",
            file=sys.stderr,
        )
        return 1
    approved = list(current.networks)
    said: list[str] = []
    if mode is Mode.APPROVED:
        if not here and not args.no_router_network:
            print("No private network here (is Wi-Fi on?)", file=sys.stderr)
            return 1
        result = _approve(here, approved, list(args.no_router_network), interactive, ask)
        if result is None:
            return 1
        approved, said = result
    kept, migrated = takeover(current.extra_hosts, mode, found, approved)
    changes |= {MODE_KEY: str(mode), NETWORKS_KEY: [str(n) for n in approved] or None}
    if kept != list(current.extra_hosts):
        changes["extra_hosts"] = kept or None
    if not write_keys(file, changes):
        return 1
    for line in [*said, *migrated]:
        print(line)
    new_name = changes[NAME_KEY] if NAME_KEY in changes else current.name
    new = LanConfig(mode, tuple(approved), new_name if isinstance(new_name, str) else None, tuple(kept))
    view = LanView(new, settings.port, here, plan(found, new, covered(settings, kept), set()))
    view.name = new.name or local_name()
    _say_served(view, daemon.running())
    return 0


def _say_served(view: LanView, running: bool) -> None:
    if view.plan.open:
        urls = view.ip_urls()
        if view.name_url:
            print(f"LAN: {view.name_url}  (now also {', '.join(urls)})")
        else:
            print(f"LAN: {', '.join(urls)}")
            print(NO_NAME)
    else:
        print("LAN: nothing to serve on this network now.")
    for note in view.plan.notes:
        print(f"note: {note}")
    print("The running daemon picks this up within 5 s; no restart." if running else "It applies when muxtower runs.")
    print("Your paired devices get a notice when this widens what LAN mode serves.")
    print(CAVEAT)
    print("Next: muxtower pair")
