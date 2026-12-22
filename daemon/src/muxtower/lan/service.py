"""LAN mode at work: every few seconds, read the config file if it changed and this machine's networks, and
listen on exactly the private addresses the plan allows (`plan.py`), through the live listeners (`live.py`).

Fails closed: a scan that fails, or a config file that does not parse, closes every LAN listener until a good
read. A socket bound to 192.168.1.20 would serve again on the next network that hands out that address, so
without a scan there is no telling it is still the approved network.

Agents run as the owner and can write the config file, so a change that widens what LAN mode exposes (it turns
on, any private network, a network approved) tells the owner once, in Todo and a push; the last state told is
kept in the state folder, so a change made while the daemon was stopped is told at its next start."""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path

from muxtower.lan import ALL_IPV4
from muxtower.lan.commands import ScanError
from muxtower.lan.config import ConfigUnreadable, LanConfig, Mode, Signature, host_name, read, signature
from muxtower.lan.live import LanServer, LiveUnavailable
from muxtower.lan.name import local_name
from muxtower.lan.notices import NOTIFIED_FILE, WideningNotices
from muxtower.lan.plan import Plan, plan
from muxtower.lan.router import probe_router
from muxtower.lan.scan import Scan, scan

logger = logging.getLogger("muxtower.lan")

TICK_SECONDS = 5.0
NAME_SECONDS = 60.0
PROBE_SECONDS = 60.0


@dataclass
class LanPorts:
    """What LAN mode reads and does outside the process, replaced in tests."""

    scan: Callable[[], Scan] = scan
    name: Callable[[], str | None] = local_name
    probe: Callable[[IPv4Address, IPv4Address], object] = probe_router
    clock: Callable[[], float] = time.monotonic


class LanService:
    def __init__(
        self,
        config_file: Path,
        port: int,
        state_dir: Path,
        tell: Callable[[str, str], object] | None = None,
        ports: LanPorts | None = None,
        inbox_changed: Callable[[], None] | None = None,
    ) -> None:
        self.inbox_changed = inbox_changed
        self.config_file = config_file
        self.port = port
        self.state_dir = state_dir
        self.notices = WideningNotices(state_dir / NOTIFIED_FILE, tell)
        self.ports = ports or LanPorts()
        self.server: LanServer | None = None
        self.covered: set[str] = set()  # the primary and fixed listeners bound at start
        self.fixed_warnings: list[str] = []  # fixed listeners that failed at start
        self.primary = ""  # the primary listener's address (`host`)
        self._signature: Signature | object = object()  # nothing read yet
        self._config = LanConfig()
        self._unreadable: str | None = None
        self._disabled: str | None = None  # uvicorn cannot add listeners: LAN mode off until a restart
        self._checked = False
        self._live: list[str] = []
        self._last_problem: str | None = None
        self._name: str | None = None
        self._name_at: float | None = None
        self._matched: set[str] = set()  # bound addresses whose router's MAC last matched an approval
        self._told = False  # a widening was told since the loop last said the Inbox changed
        self._macs: dict[str, str | None] = {}  # a bound address → its router's MAC address at the last scan
        self._probed: dict[str, float] = {}  # a router → when it was last probed

    # --- what others read ---------------------------------------------------------------------------------

    def attach(self, server: LanServer, covered: set[str], fixed_warnings: list[str], primary: str = "") -> None:
        self.server, self.covered, self.fixed_warnings = server, set(covered), fixed_warnings
        self.primary = primary

    def warnings(self) -> list[str] | None:
        found = [*self.fixed_warnings, *self._live]
        return found or None

    def guards(self, local_address: str | None) -> bool:
        """A request that came in on one of LAN mode's own listeners: its Host header is checked."""
        return bool(self.server and local_address and local_address in self.server.bound())

    def host_allowed(self, host: str | None) -> bool:
        """The Host header names this machine as LAN mode serves it: one of its addresses there, its .local name
        or `lan_name`, with this daemon's port or none. Case and one trailing dot do not matter."""
        if not host or self.server is None:
            return False
        name, port = _split_host(host.strip().lower())
        if port is not None and port != self.port:
            return False
        name = name.removesuffix(".")
        allowed = set(self.server.bound()) | {n for n in (self._name, self._config.name) if n}
        return name in allowed or (host_name(name) or "") in allowed

    # --- the loop ------------------------------------------------------------------------------------------

    async def run_loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:  # anything unforeseen is no good check: fail closed, as for a failed scan
                logger.exception("LAN mode check failed")
                self._fail("LAN mode is off: its check failed")
            server = self.server
            await asyncio.sleep(0.2 if server is not None and not server.started else TICK_SECONDS)

    def close(self) -> None:
        if self.server is not None:
            self.server.close_all()

    async def tick(self) -> None:
        server = self.server
        if server is None or not server.ready or self._disabled:
            return
        config = await asyncio.to_thread(self._read_config)
        if self._told and self.inbox_changed is not None:
            self._told = False
            self.inbox_changed()  # on the loop: the app's Todo list follows
        if self._unreadable:
            self._fail(f"LAN mode is off: {self._unreadable}")
            return
        notes = []
        if self.primary == ALL_IPV4:
            if config.mode is Mode.APPROVED:
                notes.append("approved mode has no effect while host = 0.0.0.0 listens on every interface")
        elif ALL_IPV4 in self.covered and ALL_IPV4 not in config.extra_hosts:
            notes.append("0.0.0.0 is still served until muxtower restarts")
        if config.mode is None:
            self._close_every()
            self._settle(notes, None)
            return
        if not self._checked:  # only once LAN mode is on: an install without it hears nothing of uvicorn
            self._checked = True
            try:
                server.check()
            except LiveUnavailable as exc:
                self._disable(str(exc))
                return
        try:
            found = await asyncio.to_thread(self.ports.scan)
        except ScanError as exc:
            self._fail(f"LAN mode is off: this machine's networks could not be read ({exc})")
            return
        # Kept with an unknown router only what was last seen on an approved router (never a private-mode bind).
        result = plan(found, config, self.covered, server.bound() & self._matched)
        await asyncio.to_thread(self._probe, result)
        for address in server.bound() - set(result.open):
            server.remove(address)
            self._macs.pop(address, None)
            self._matched.discard(address)
            logger.info("LAN: stopped listening on %s", address)
        problems = await self._open(server, result)
        for address, place in result.open.items():
            self._macs[address] = place.network.mac
            if place.network.mac is not None:
                if any(e.same_place(place.network) and e.mac == place.network.mac for e in config.networks):
                    self._matched.add(address)
                else:
                    self._matched.discard(address)
        if set(result.open) and (self._name_at is None or self.ports.clock() - self._name_at > NAME_SECONDS):
            self._name = await asyncio.to_thread(self.ports.name)
            self._name_at = self.ports.clock()
        self._settle([*notes, *result.notes, *problems], None)

    async def _open(self, server: LanServer, result: Plan) -> list[str]:
        problems = []
        for address in sorted(set(result.open) - server.bound()):
            try:
                await server.add(address, self.port)
            except LiveUnavailable as exc:
                self._disable(str(exc))
                return [self._disabled or ""]
            except OSError as exc:
                problems.append(f"cannot listen on LAN address {address}: {exc.strerror or exc}")
                continue
            self._name_at = None  # a new network: its name is read again
            logger.info("LAN: listening on %s (%s)", address, result.open[address].network)
        return problems

    # --- helpers -------------------------------------------------------------------------------------------

    def _read_config(self) -> LanConfig:
        now = signature(self.config_file)
        if now == self._signature:
            return self._config
        try:
            config = read(self.config_file)
        except ConfigUnreadable as exc:
            self._unreadable = str(exc)
            self._signature = now
            return self._config
        self._signature, self._config, self._unreadable = now, config, None
        self._told = self.notices.seen(config) or self._told
        return config

    def _probe(self, result: Plan) -> None:
        """Ask the kernel for an unknown router's MAC address: at once when it was known on the last scan (a link
        change flushes the ARP table), else at most once a minute per router."""
        now = self.ports.clock()
        for place in result.unidentified:
            gateway = place.network.gateway
            if gateway is None:
                continue
            was_known = self._macs.get(place.address) is not None
            last = self._probed.get(str(gateway))
            if was_known or last is None or now - last >= PROBE_SECONDS:
                self._probed[str(gateway)] = now
                self.ports.probe(gateway, IPv4Address(place.address))
            if was_known:
                self._macs[place.address] = None

    def _close_every(self) -> None:
        if self.server is not None:
            for address in self.server.bound():
                self.server.remove(address)
        self._macs.clear()
        self._matched.clear()

    def _fail(self, problem: str) -> None:
        self._close_every()
        self._settle([problem], problem)

    def _disable(self, why: str) -> None:
        self._disabled = f"LAN mode cannot follow the network with this uvicorn: {why}"
        if self.server is not None:
            self.server.close_all()
        self._settle([self._disabled], self._disabled)

    def _settle(self, live: list[str], problem: str | None) -> None:
        self._live = live
        if problem != self._last_problem:
            if problem:
                logger.error("%s", problem)
            elif self._last_problem:
                logger.info("LAN mode: the problem is over (%s)", self._last_problem)
            self._last_problem = problem


def _split_host(host: str) -> tuple[str, int | None]:
    if host.startswith("["):
        name, _, rest = host.partition("]")
        port = rest.removeprefix(":")
        return name + "]", int(port) if port.isdigit() else (None if not port else -1)
    name, sep, port = host.rpartition(":")
    if not sep:
        return host, None
    return name, int(port) if port.isdigit() else -1
