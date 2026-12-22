"""LAN mode at work: every few seconds, read the config file if it changed and this machine's networks, and
listen on exactly the private addresses the plan allows (`plan.py`), through the live listeners (`live.py`).

Fails closed: a scan that fails, or a config file that does not parse, closes every LAN listener until a good
read. A socket bound to 192.168.1.20 would serve again on the next network that hands out that address, so
without a scan there is no telling it is still the approved network. A router whose MAC address cannot be read is
asked for (not on macOS), and its network served on trust after a while (`waits.py`).

Agents run as the owner and can write the config file, so a change that widens what LAN mode exposes (it turns
on, any private network, a network approved) tells the owner once, in Todo and a push; the last state told is
kept in the state folder, so a change made while the daemon was stopped is told at its next start."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from pathlib import Path

from muxtower.lan import ALL_IPV4
from muxtower.lan.commands import ScanError
from muxtower.lan.config import ConfigUnreadable, LanConfig, Mode, Signature, host_name, read, signature
from muxtower.lan.live import LanServer, LiveUnavailable
from muxtower.lan.name import local_name
from muxtower.lan.notices import NOTIFIED_FILE, WideningNotices
from muxtower.lan.plan import Plan, places, plan
from muxtower.lan.router import Probe, router_probe
from muxtower.lan.scan import Scan, scan
from muxtower.lan.waits import Behind, RouterWaits, awake_or_not, behind

logger = logging.getLogger("muxtower.lan")

TICK_SECONDS = 5.0
WAITING_TICK_SECONDS = 2.0  # while a router is asked for
NAME_SECONDS = 60.0


@dataclass
class LanPorts:
    """What LAN mode reads and does outside the process, replaced in tests."""

    scan: Callable[[], Scan] = scan
    name: Callable[[], str | None] = local_name
    probe: Probe | None = field(default_factory=router_probe)
    clock: Callable[[], float] = awake_or_not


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
        self._matched: dict[str, Behind] = {}  # served addresses, and the network each was last confirmed on
        self._waits = RouterWaits()
        self._told = False  # a widening was told since the loop last said the Inbox changed

    # --- what others read ---------------------------------------------------------------------------------

    def attach(self, server: LanServer, covered: set[str], fixed_warnings: list[str], primary: str = "") -> None:
        self.server, self.covered, self.fixed_warnings = server, set(covered), fixed_warnings
        self.primary = primary

    def warnings(self) -> list[str] | None:
        found = [*self.fixed_warnings, *self._live]
        return found or None

    @property
    def config(self) -> LanConfig | None:
        """LAN mode as the config file had it last; None: off, unreadable or not possible here."""
        off = self._unreadable or self._disabled or self._config.mode is None
        return None if off else self._config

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
            await asyncio.sleep(0.2 if server is not None and not server.started else self._pause())

    def _pause(self) -> float:
        return WAITING_TICK_SECONDS if self._waits.waiting(self.ports.clock()) else TICK_SECONDS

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
        now = self.ports.clock()
        if self._waits.late(now):
            self._matched.clear()
        held = self._held(found, server.bound())
        result = plan(found, config, self.covered, held, self._waits.over(places(found), now))
        self._follow(found, result, held, now)
        for address in server.bound() - set(result.open):
            server.remove(address)
            logger.info("LAN: stopped listening on %s", address)
        problems = await self._open(server, result)
        await asyncio.to_thread(self._ask, result, now)  # last: what must close is closed by now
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
        before, after = set(self._config.networks), set(config.networks)
        if before - after:
            self._matched.clear()  # what an approval that is gone let in is judged anew
            self._waits.clear()
        if before != after:
            self._waits.forgive()
        self._signature, self._config, self._unreadable = now, config, None
        self._told = self.notices.seen(config) or self._told
        return config

    def _held(self, found: Scan, bound: set[str]) -> set[str]:
        """Bound addresses still on the network they were last confirmed on, as far as can be seen: no router seen
        now is no other router. Never a private-mode bind."""
        held = set()
        for place in places(found):
            subnet, gateway = self._matched.get(place.address, (None, None))
            if place.address in bound and subnet == place.network.subnet and place.network.gateway in (None, gateway):
                held.add(place.address)
        return held

    def _follow(self, found: Scan, result: Plan, held: set[str], now: float) -> None:
        """Keeps what this check said of each router."""
        kept = {address: self._matched[address] for address in held if address in result.open}
        self._matched = kept | {a: behind(p) for a, p in result.open.items() if a in result.confirmed}
        for address in result.confirmed:
            if self._waits.answered(address):
                logger.info("LAN: the router of %s is known now", address)
        for place in places(found):
            if place.address in result.refuted:
                self._waits.refute(place, now)

    def _ask(self, result: Plan, now: float) -> None:
        """Has the kernel look up the MAC address of each router not confirmed, for the next check to read. On macOS
        nothing is sent: the next check only reads again."""
        for place in result.unidentified:
            due, gateway = self._waits.due(place, now), place.network.gateway
            if due and gateway is not None and self.ports.probe is not None:
                self.ports.probe(gateway, IPv4Address(place.address))

    def _close_every(self) -> None:
        if self.server is not None:
            for address in self.server.bound():
                self.server.remove(address)
        self._matched.clear()
        self._waits.clear()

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
