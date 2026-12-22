"""`muxtower expose lan`: LAN mode, which serves the daemon on this machine's private addresses and follows the
network (`lan/`), on networks the owner approved or on any private network.

It writes the config file only (`lan`, `lan_networks`, `lan_name`, and extra_hosts when it moves a fixed
listener over), in one atomic write; a running daemon reads it again within seconds. The command's token gets
no new power: nothing here goes through the API."""

import argparse
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from muxtower.cli.client import LocalDaemon
from muxtower.cli.config_file import Value, write_keys
from muxtower.cli.lan_fixed import takeover
from muxtower.cli.lan_view import CAVEAT, NO_NAME, LanView, config_file, covered, identified
from muxtower.config import Settings
from muxtower.lan import ALL_IPV4, http_url
from muxtower.lan.commands import ScanError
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
from muxtower.lan.identify import missing
from muxtower.lan.name import local_name
from muxtower.lan.networks import Network, parse_network, rfc1918
from muxtower.lan.plan import Place, places, plan
from muxtower.lan.router import Unknown, couldnt_read, next_step
from muxtower.lan.scan import scan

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


def _no_router(network: Network, extra_cidrs: list[str], ask: Callable[[str], str] | None) -> tuple[bool, str]:
    cidr = str(network.subnet)
    warning = f"{cidr} has no router: it would be identified only by its address range"
    yes = cidr in extra_cidrs or (ask is not None and _ask(f"{warning}. Approve it? [y/N] ", ask) == "y")
    return yes, f"{warning}: not approved. `muxtower expose lan --no-router-network {cidr}` approves it."


@dataclass
class Approval:
    networks: list[Network]
    said: list[str] = field(default_factory=list)
    unread: bool = False  # a router's MAC address could not be read: its network is not approved


def _approve(
    here: list[Place], approved: list[Network], extra_cidrs: list[str], ask: Callable[[str], str] | None
) -> Approval | None:
    """`ask` is None when there is nobody to ask."""
    result = Approval(approved)
    said = result.said
    by_router: dict[tuple[object, object], list[Place]] = {}  # two interfaces may be on one network
    for place in here:
        by_router.setdefault((place.network.subnet, place.network.gateway), []).append(place)
    for on_it in by_router.values():
        network = on_it[0].network
        at = f"{network.subnet} via {network.gateway}"
        if network.gateway is None:
            yes, refusal = _no_router(network, extra_cidrs, ask)
            if not yes:
                said.append(refusal)
                continue
            entries = [Network(network.subnet, None)]
        elif rfc1918(network.gateway) is None or network.gateway not in network.subnet:
            said.append(f"{at}: not approved, its router is outside that private network.")  # as parse_network
            continue
        else:
            entries = list(dict.fromkeys(p.network for p in on_it if p.network.mac))
        if not entries:
            why = on_it[0].why or Unknown.NO_ENTRY
            said.append(f"{at}: not approved, {couldnt_read(why)}. {next_step(why, network.gateway)}")
            result.unread = True
        for entry in entries:
            if entry in result.networks:
                said.append(f"Already approved: {entry}")
                continue
            # Added beside any approval at the same address: with factory-default subnets, approving a café there
            # must not un-approve home. `--forget` removes what is no longer wanted.
            others = [n for n in result.networks if n.same_place(entry)]
            result.networks = [*result.networks, entry]
            beside = f" (another router at the same address as {others[0]})" if others else ""
            said.append(f"Approved {entry}{beside}")
    for cidr in extra_cidrs:
        entry_or_none = parse_network(f"{cidr} via none")
        if entry_or_none is None:
            print(f"{cidr}: not a private IPv4 network (e.g. 10.9.0.0/24)", file=sys.stderr)
            return None
        if entry_or_none not in result.networks:
            result.networks = [*result.networks, entry_or_none]
            said.append(f"Approved {entry_or_none} (no router: known only by its address range)")
    return result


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
    unread = False
    if mode is Mode.APPROVED:
        if not here and not args.no_router_network:
            print("No private network here (is Wi-Fi on?)", file=sys.stderr)
            return 1
        if missing(found):
            print("Asking the router for its hardware address…", flush=True)
            found = identified(found)  # everything below reads this scan, never the one before
            here = places(found)
        result = _approve(here, approved, list(args.no_router_network), ask if interactive else None)
        if result is None:
            return 1
        approved, said, unread = result.networks, result.said, result.unread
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
    held = covered(settings, kept)
    fixed = [p.address for p in here if p.address in held or ALL_IPV4 in held]
    _say_served(view, daemon.running(), fixed, unread)
    return 1 if unread and not view.plan.open else 0


def _say_served(view: LanView, running: bool, fixed: list[str], unread: bool) -> None:
    """`fixed`: this machine's addresses that listeners outside LAN mode hold. `unread`: a router was not read."""
    if view.plan.open:
        urls = view.ip_urls()
        if view.name_url:
            print(f"LAN: {view.name_url}  (now also {', '.join(urls)})")
        else:
            print(f"LAN: {', '.join(urls)}")
            print(NO_NAME)
    elif fixed:
        urls = [http_url(address, view.port) for address in fixed]
        print(f"LAN: nothing more to serve here now. Still served as before by a fixed listener: {', '.join(urls)}")
    else:
        print("LAN: nothing to serve on this network now.")
    for note in view.plan.notes:
        print(f"note: {note}")
    print("The running daemon picks this up within 5 s; no restart." if running else "It applies when muxtower runs.")
    print("Your paired devices get a notice when this widens what LAN mode serves.")
    if view.plan.open or fixed:
        print(CAVEAT)
    if view.plan.open or (fixed and not unread):
        print("Next: muxtower pair")
