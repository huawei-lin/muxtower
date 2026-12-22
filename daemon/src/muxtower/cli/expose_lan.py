"""`muxtower expose lan`: LAN mode, which serves the daemon on this machine's private addresses and follows the
network (`lan/`), on networks and address ranges the owner approved or on every private network it joins.

Asked for, it is turned on: a router whose MAC address cannot be read is no reason to refuse, only a line that says
so. It writes the config file only (`lan`, `lan_networks`, `lan_name`, and extra_hosts when it moves a fixed
listener over); a running daemon reads it again within seconds. The command's token gets no new power: nothing here
goes through the API."""

import argparse
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from muxtower.cli.client import LocalDaemon
from muxtower.cli.config_file import Value, write_keys
from muxtower.cli.lan_ask import Choice, Picked, pick, range_risk, subnets
from muxtower.cli.lan_fixed import takeover
from muxtower.cli.lan_view import LanView, config_file, covered, identified, serving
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
from muxtower.lan.name import local_name
from muxtower.lan.networks import Network, by_range, parse_network
from muxtower.lan.plan import Place, places
from muxtower.lan.scan import Scan, scan

LIMITED = "LAN is limited to approved networks."
RUN_AGAIN = "run this again on your network."
UNCONFIRMED = "Couldn't confirm the router, so any network with these same addresses counts as this one."
NO_ROUTER = "No router seen here, so any network with these same addresses counts as this one."
ROUTER_LATER = "To end that, with the router in sight: muxtower expose lan --this-network"
TRUSTED = "Plain HTTP, so use it on networks you trust."
PLAIN = "LAN is plain HTTP."
UNTRUSTED = "Plain HTTP: on Wi-Fi you don't control, others could read your token and control your sessions."
BACK = "Back to one network: muxtower expose lan --this-network"
START = "Nothing is running now. Start it: muxtower serve (or muxtower setup, for a service)"


def _off(file: Path, settings: Settings) -> int:
    if not write_keys(file, {MODE_KEY: None, NETWORKS_KEY: None, NAME_KEY: None, "extra_hosts": None}):
        return 1
    print("LAN is off: approved networks forgotten, fixed listeners removed.")
    if settings.extra_hosts:
        print("Restart muxtower to close the fixed listeners.")
    return 0


def _forget(file: Path, current: LanConfig, here: list[Place], changes: dict[str, Value]) -> int:
    def is_here(entry: Network) -> bool:
        return any(
            entry.subnet == p.network.subnet
            and (p.network.gateway is None or entry.gateway in (None, p.network.gateway))
            for p in here
        )

    gone = [n for n in current.networks if is_here(n)]
    kept = [str(n) for n in current.networks if not is_here(n)]
    if not write_keys(file, {NETWORKS_KEY: kept or None, **changes}):
        return 1
    for network in gone:
        print(f"No longer approved: {network}")
    if not gone:
        print("No network this machine is on now was approved.")
    return 0


def _approve(here: list[Place], approved: list[Network], extra: list[Network]) -> list[Network]:
    """The approvals with the networks here: by the router's MAC address when it was read, else without. One whose
    address range is approved needs none. One with no router in sight goes by its range: a VPN can hide the router,
    and LAN must not go off when it shows. "via none" is only what --no-router-network asks for."""
    here = [place for place in here if not by_range(place.network, approved)]
    by_router: dict[tuple[object, object], list[Network]] = {}  # two interfaces may be on one network
    for place in here:
        by_router.setdefault((place.network.subnet, place.network.gateway), []).append(place.network)
    for on_it in by_router.values():
        known = [n for n in on_it if n.mac]
        if not known and any(_covers(entry, on_it[0]) for entry in [*approved, *extra]):
            # Beside an approval with a MAC address, one without would switch that check off here for good.
            continue
        if on_it[0].gateway is None:
            ranged = Network(on_it[0].subnet, None, anywhere=True)
            approved = [*approved, *([ranged] if parse_network(str(ranged)) else [])]
            continue
        for network in known or on_it[:1]:
            # What it replaces says less of the same network. Another router's approval stays: with factory-default
            # subnets, approving a café must not un-approve home. `--forget` removes what is no longer wanted.
            less = [Network(network.subnet, network.gateway), Network(network.subnet, None)]
            approved = [n for n in approved if n == network or n not in less or n in extra]
            if network not in approved and parse_network(str(network)):
                approved = [*approved, network]
    return [*approved, *(n for n in extra if n not in approved)]


def _covers(entry: Network, network: Network) -> bool:
    """An approval that serves this network, whose router's MAC address is not known now (`plan.py`)."""
    return entry.same_place(network) or (network.gateway is None and entry.subnet == network.subnet)


def _without_ranges(choice: Choice, approved: tuple[Network, ...], here: list[Place]) -> list[Network]:
    """The approvals `choice` keeps, before any is added. Limited to this network, the ranges here go; on no network,
    or with none readable, there is no telling which is meant: all of them go."""
    if choice is not Choice.ROUTER:
        return list(approved)
    gone = {place.network.subnet for place in here} or {n.subnet for n in approved}
    return [n for n in approved if not (n.anywhere and n.subnet in gone)]


def _narrow(file: Path, current: LanConfig, kept: list[Network]) -> list[str] | None:
    """Every network to approved ones, a range to its router: written before anything that could fail. What the
    owner must know of it; None when it could not be written."""
    extra_hosts, said = takeover(current.extra_hosts, Mode.APPROVED, Scan(), [])
    changes: dict[str, Value] = {MODE_KEY: str(Mode.APPROVED), NETWORKS_KEY: [str(n) for n in kept] or None}
    if extra_hosts != list(current.extra_hosts):
        changes["extra_hosts"] = extra_hosts or None
    return said if write_keys(file, changes) else None


def _limited(why: str, gone: list[Network]) -> list[str]:
    said = [f"{LIMITED} {why}: {RUN_AGAIN}"]
    if gone:
        said.append(f"No longer on by address range: {', '.join(str(n.subnet) for n in gone)}")
    return said


def _parse_extra(cidrs: list[str]) -> list[Network] | None:
    found = []
    for cidr in cidrs:
        network = parse_network(f"{cidr} via none")
        if network is None:
            print(f"{cidr}: not a private IPv4 network (e.g. 10.9.0.0/24)", file=sys.stderr)
            return None
        found.append(network)
    return found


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
    extra = _parse_extra(list(args.no_router_network))
    if extra is None:
        return 1
    problem = ""
    try:
        found = scan()
    except ScanError as exc:
        found, problem = Scan(), f"Cannot read this machine's networks: {exc}"
    here = places(found)
    if args.forget:
        if problem:
            print(problem, file=sys.stderr)
            return 1
        return _forget(file, current, here, changes)
    if problem and current.mode is not Mode.PRIVATE and not any(n.anywhere for n in current.networks):
        print(problem, file=sys.stderr)  # nothing to narrow either
        return 1
    interactive = sys.stdin.isatty() if interactive is None else interactive
    picked = pick(args, current, here, ask if interactive else None)
    mode = picked.mode(current.mode)
    approved = _without_ranges(picked.choice, current.networks, here)
    gone = [n for n in current.networks if n not in approved]
    narrowed = mode is Mode.APPROVED and (current.mode is Mode.PRIVATE or bool(gone))
    still = _narrow(file, current, approved) if narrowed else []
    if still is None:
        return 1
    if mode is Mode.APPROVED and settings.host == ALL_IPV4:
        print(
            "host = 0.0.0.0 listens on every interface: approving networks would have no effect. "
            "Set host to 127.0.0.1 first.",
            file=sys.stderr,
        )
        return 1
    if problem or (mode is Mode.APPROVED and not here and not extra):
        if narrowed:
            if changes and not write_keys(file, changes):
                return 1
            for line in [*_limited(problem or "None here now", gone), *still]:
                print(line)
            return 0
        print(problem or "No private network here (is Wi-Fi on?)", file=sys.stderr)
        return 1
    if mode is Mode.APPROVED:
        if picked.choice is Choice.RANGE:
            ranges = dict.fromkeys(Network(place.network.subnet, None, anywhere=True) for place in here)
            approved += [n for n in ranges if n not in approved and parse_network(str(n))]
        found = identified(found, approved)  # everything below reads this scan, never the one before
        here = places(found)
        chosen = approved
        approved = _approve(here, approved, extra)
        blind = [p for p in here if by_range(p.network, approved) and not by_range(p.network, chosen)]
    else:
        blind = []
    kept, said = takeover(current.extra_hosts, mode, found, approved)
    changes |= {MODE_KEY: str(mode), NETWORKS_KEY: [str(n) for n in approved] or None}
    if kept != list(current.extra_hosts):
        changes["extra_hosts"] = kept or None
    if not write_keys(file, changes):
        return 1
    new_name = changes[NAME_KEY] if NAME_KEY in changes else current.name
    new = LanConfig(mode, tuple(approved), new_name if isinstance(new_name, str) else None, tuple(kept))
    held = covered(settings, kept)
    view = LanView(new, settings.port, here, serving(found, new, held))
    view.name = new.name or local_name()
    fixed = [p for p in here if p.address in held or ALL_IPV4 in held]
    for line in [*_result(view, daemon.running(), fixed, picked, blind), *said]:
        print(line)
    return 0


def _caution(view: LanView, here: list[Place], blind: list[Place]) -> list[str]:
    """That a network here is known by less than its router's MAC address, when its approval says no more. With
    several networks here, which one."""
    if view.config.mode is not Mode.APPROVED:
        return []
    confirmed = [place for address, place in view.plan.open.items() if address in view.plan.confirmed]
    unread = [p for p in confirmed if p.network.gateway and replace(p.network, mac=None) in view.config.networks]
    alone = [p for p in confirmed if p.network.gateway is None]
    alone += [p for p in blind if p.address in view.plan.open]
    about, line = (unread, UNCONFIRMED) if unread else (alone, NO_ROUTER)
    if not about:
        return []
    which = "" if subnets(about) == subnets(here) else f" ({subnets(about)})"
    later = [ROUTER_LATER] if line is NO_ROUTER and blind else []
    return [line.replace(", so", f"{which}, so", 1), *later]


def _result(view: LanView, running: bool, fixed: list[Place], picked: Picked, blind: list[Place]) -> list[str]:
    """A few lines: what is served now, one reminder, what to do next. `fixed`: this machine's places that listeners
    outside LAN mode hold. `blind`: those approved by their range just now because no router was seen."""
    every = view.config.mode is Mode.PRIVATE
    here = [*view.plan.open.values(), *fixed]
    ranged = [] if every else [p for p in here if by_range(p.network, view.config.networks) and p not in blind]
    where = subnets(ranged)
    # The risk is said once: by the question, else here when a flag chose it.
    if every:
        reminder = PLAIN if picked.asked else UNTRUSTED
    elif ranged:
        reminder = f"{range_risk(ranged)} {PLAIN}" if picked.choice is Choice.RANGE and not picked.asked else PLAIN
    else:
        reminder = TRUSTED
    back = [BACK] if every or ranged else []
    urls = [*([view.name_url] if view.name_url else []), *view.ip_urls()]
    urls += [f"{http_url(place.address, view.port)} (fixed listener)" for place in fixed]
    also_ranged = []
    if every:
        on, will = "LAN is on, on every network", "for every network"
    elif ranged and len(ranged) == len(here):
        on, will = f"LAN is on, wherever {where} is used", f"wherever {where} is used,"
    else:
        on, will = "LAN is on", f"for {subnets(here) or 'the networks you approved'}"
        also_ranged = [f"On any router: {where}"] if ranged else []
    if not running:
        saved = f"Saved: LAN will be on {will} when muxtower runs for this user."
        return [saved, *also_ranged, *_caution(view, here, blind), reminder, START, *back]
    if not urls:
        none = "This machine is on none now." if every else "This machine is on no network you approved."
        return [f"{on}. {none}", reminder, *back]
    also = f" (also {', '.join(urls[1:])})" if urls[1:] else ""
    return [
        f"{on}: {urls[0]}{also}",
        *also_ranged,
        *_caution(view, here, blind),
        f"{reminder} Next: muxtower pair",
        *back,
    ]
