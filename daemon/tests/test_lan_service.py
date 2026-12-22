"""LAN mode's loop over made-up scans and a fake server: it follows the network, fails closed, tells the owner
when exposure widens, and asks for an unknown router's MAC address."""

import errno
import json
from ipaddress import IPv4Address, IPv4Interface
from pathlib import Path
from typing import Any, cast

import pytest

from muxtower.lan.commands import ScanError
from muxtower.lan.live import LanServer, LiveUnavailable
from muxtower.lan.router import Sent
from muxtower.lan.scan import Interface, Scan
from muxtower.lan.service import NOTIFIED_FILE, TICK_SECONDS, WAITING_TICK_SECONDS, LanPorts, LanService
from muxtower.lan.waits import awake_or_not

MAC = "02:00:5e:00:53:01"
OTHER = "02:00:5e:00:53:99"
PLACE = "192.168.77.0/24 via 192.168.77.1"
HOME = f"{PLACE} at {MAC}"


def home(mac: str | None = MAC, router: str | None = "192.168.77.1") -> Interface:
    gateway = IPv4Address(router) if router else None
    return Interface("eth0", True, (IPv4Interface("192.168.77.20/24"),), gateway, mac if gateway else None)


def office() -> Interface:
    return Interface("wlan0", True, (IPv4Interface("10.20.30.40/24"),), IPv4Address("10.20.30.1"), "02:00:5e:00:53:02")


class FakeServer:
    def __init__(self) -> None:
        self.started, self.should_exit, self.closed = True, False, False
        self.listening: set[str] = set()
        self.fail: dict[str, OSError] = {}
        self.broken = False

    @property
    def ready(self) -> bool:
        return self.started and not self.should_exit and not self.closed

    def check(self) -> None:
        if self.broken:
            raise LiveUnavailable("uvicorn has no http_protocol_class")

    def bound(self) -> set[str]:
        return set(self.listening)

    async def add(self, address: str, port: int) -> None:
        if address in self.fail:
            raise self.fail[address]
        self.listening.add(address)

    def remove(self, address: str) -> None:
        self.listening.discard(address)

    def close_all(self) -> None:
        self.closed = True
        self.listening.clear()


class World:
    def __init__(self, tmp: Path) -> None:
        self.config = tmp / "config.toml"
        self.state = tmp / "state"
        self.scan: Scan | Exception = Scan((home(),))
        self.told: list[tuple[str, str]] = []
        self.inbox: list[int] = []
        self.asks: list[tuple[str, str]] = []
        self.now = 1000.0
        self.server = FakeServer()

    def ports(self) -> LanPorts:
        def scan() -> Scan:
            if isinstance(self.scan, Exception):
                raise self.scan
            return self.scan

        return LanPorts(
            scan=scan,
            name=lambda: "build-box.local",
            probe=self.probe,
            clock=lambda: self.now,
        )

    def probe(self, gateway: IPv4Address, source: IPv4Address) -> Sent:
        self.asks.append((str(gateway), str(source)))
        return Sent.SENT

    async def pass_time(self, lan: LanService, seconds: float) -> None:
        """As the loop does: a check, the pause it asks for, a check."""
        until = self.now + seconds
        while self.now < until:
            self.now = min(until, self.now + lan._pause())
            await lan.tick()

    def service(self, covered: set[str] | None = None) -> LanService:
        lan = LanService(
            self.config, 8731, self.state, lambda t, x: self.told.append((t, x)), self.ports(),
            inbox_changed=lambda: self.inbox.append(1),
        )  # fmt: skip
        lan.attach(cast(LanServer, self.server), covered or {"127.0.0.1"}, [])
        return lan

    def write(self, text: str) -> None:
        self.config.write_text(text)
        stat = self.config.stat()  # a new signature even within the same tick of the clock
        import os

        os.utime(self.config, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


async def test_follows_the_network_and_closes_off_it(world: World) -> None:
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    lan = world.service()
    await lan.tick()
    assert world.server.listening == {"192.168.77.20"} and lan.warnings() is None
    world.scan = Scan((office(),))  # another network: not approved
    await lan.tick()
    assert world.server.listening == set()
    world.scan = Scan((home(),))
    await lan.tick()
    assert world.server.listening == {"192.168.77.20"}


async def test_an_approval_written_while_it_runs_is_picked_up_and_a_removal_closes_at_once(world: World) -> None:
    world.write('lan = "approved"\n')
    lan = world.service()
    await lan.tick()
    assert world.server.listening == set()
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    await lan.tick()
    assert world.server.listening == {"192.168.77.20"}
    world.write('lan = "approved"\n')
    await lan.tick()
    assert world.server.listening == set()
    world.write(f'lan_networks = ["{HOME}"]\n')  # mode off
    await lan.tick()
    assert world.server.listening == set()


async def test_fails_closed_on_a_failed_scan_or_a_broken_config(world: World) -> None:
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    lan = world.service()
    await lan.tick()
    world.scan = ScanError("cannot run ip")
    await lan.tick()
    assert world.server.listening == set()
    assert "could not be read" in (lan.warnings() or [""])[0]
    world.scan = Scan((home(),))
    await lan.tick()
    assert world.server.listening == {"192.168.77.20"}
    world.write("lan = [\n")
    await lan.tick()
    assert world.server.listening == set() and "does not parse" in (lan.warnings() or [""])[0]
    await lan.tick()  # unchanged and still broken: still off
    assert world.server.listening == set()
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    await lan.tick()
    assert world.server.listening == {"192.168.77.20"} and lan.warnings() is None


async def test_a_failed_bind_is_a_warning_and_is_tried_again(world: World) -> None:
    world.write('lan = "private"\n')
    world.server.fail["192.168.77.20"] = OSError(errno.EADDRINUSE, "Address already in use")
    lan = world.service()
    await lan.tick()
    assert lan.warnings() == ["cannot listen on LAN address 192.168.77.20: Address already in use"]
    del world.server.fail["192.168.77.20"]
    await lan.tick()
    assert world.server.listening == {"192.168.77.20"} and lan.warnings() is None


async def test_uvicorn_without_what_it_needs_turns_lan_mode_off(world: World) -> None:
    world.write('lan = "private"\n')
    world.server.broken = True
    lan = world.service()
    await lan.tick()
    assert world.server.closed and "cannot follow the network" in (lan.warnings() or [""])[0]
    await lan.tick()
    assert world.server.listening == set()


async def test_uvicorn_is_not_checked_until_lan_mode_is_on(world: World) -> None:
    world.server.broken = True
    lan = world.service()
    await lan.tick()  # no config file, no mode
    assert lan.warnings() is None and not world.server.closed
    world.write('lan = "private"\n')
    await lan.tick()
    assert world.server.closed and "cannot follow the network" in (lan.warnings() or [""])[0]


async def test_nothing_is_added_before_uvicorn_started(world: World) -> None:
    world.write('lan = "private"\n')
    world.server.started = False
    lan = world.service()
    await lan.tick()
    assert world.server.listening == set()


async def test_widening_tells_the_owner_once_and_across_restarts(world: World) -> None:
    world.write('lan = "approved"\n')
    await world.service().tick()  # the first run: kept, told to no one
    assert world.told == [] and json.loads((world.state / NOTIFIED_FILE).read_text())["mode"] == "approved"
    world.write('lan = "private"\n')  # written while the daemon is stopped
    lan = world.service()
    await lan.tick()
    assert len(world.told) == 1 and "every private network" in world.told[0][1]
    assert world.inbox == [1]  # the app's Todo list is told it changed
    await lan.tick()
    assert len(world.told) == 1
    world.write('lan = "approved"\n')  # narrowing: nothing to tell
    await lan.tick()
    assert len(world.told) == 1
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    await lan.tick()
    assert len(world.told) == 2 and f"network approved: {HOME}" in world.told[1][1]


SERVED = {"192.168.77.20"}


async def test_an_unconfirmed_router_is_asked_for_then_its_network_served(world: World) -> None:
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    world.scan = Scan((home(mac=None),))
    lan = world.service()
    await lan.tick()
    assert world.asks == [("192.168.77.1", "192.168.77.20")]
    assert lan._pause() == WAITING_TICK_SECONDS
    await world.pass_time(lan, 9)
    assert world.server.listening == set() and len(world.asks) == 5
    await world.pass_time(lan, 1)
    assert world.server.listening == SERVED and lan.warnings() is None and world.told == []
    assert lan._pause() == TICK_SECONDS
    await world.pass_time(lan, 40)
    assert len(world.asks) == 5  # no more than five in a row
    await world.pass_time(lan, 125)
    assert len(world.asks) == 7  # then once a minute
    world.scan = Scan((home(mac=OTHER),))
    await lan.tick()
    assert world.server.listening == set() and "router changed" in (lan.warnings() or [""])[0]
    world.scan = Scan((home(mac=None),))  # its entry expires: still that other router
    await world.pass_time(lan, 60)
    assert world.server.listening == set()
    world.scan = Scan((home(),))
    await lan.tick()
    assert world.server.listening == SERVED


async def test_a_router_known_before_keeps_its_network_served_and_is_asked_at_once(world: World) -> None:
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    lan = world.service()
    await lan.tick()
    assert world.asks == []
    for unseen in (home(mac=None), home(router=None)):  # the ARP entry expired; a VPN hides the default route
        world.scan = Scan((unseen,))
        await world.pass_time(lan, 20)
        assert world.server.listening == SERVED
    assert len(world.asks) == 5


async def test_the_wait_starts_again_on_another_network(world: World) -> None:
    second = "192.168.77.0/24 via 192.168.77.254 at 02:00:5e:00:53:07"
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}", "{second}"]\n')
    world.scan = Scan((home(mac=None),))
    lan = world.service()
    await lan.tick()
    await world.pass_time(lan, 10)
    assert world.server.listening == SERVED
    world.scan = Scan((home(mac=None, router="192.168.77.254"),))
    await lan.tick()
    assert world.server.listening == set()
    await world.pass_time(lan, 8)
    assert world.server.listening == set()
    await world.pass_time(lan, 2)
    assert world.server.listening == SERVED


async def test_a_confirmed_network_is_not_trusted_behind_another_router(world: World) -> None:
    second = "192.168.77.0/24 via 192.168.77.254 at 02:00:5e:00:53:07"
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}", "{second}"]\n')
    lan = world.service()
    await lan.tick()
    world.scan = Scan((home(mac=None, router="192.168.77.254"),))
    await lan.tick()
    assert world.server.listening == set()


@pytest.mark.parametrize("before", [None, MAC])
async def test_after_sleep_an_unconfirmed_network_waits_again(world: World, before: str | None) -> None:
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    world.scan = Scan((home(mac=before),))
    lan = world.service()
    await lan.tick()
    await world.pass_time(lan, 10)
    assert world.server.listening == SERVED
    world.scan = Scan((home(mac=None),))
    world.now += 3600  # no check meanwhile: it may have woken up elsewhere
    await lan.tick()
    assert world.server.listening == set()
    await world.pass_time(lan, 10)
    assert world.server.listening == SERVED


def test_the_clock_counts_sleep() -> None:
    import time

    assert awake_or_not() >= time.monotonic() - 1


async def test_an_approval_without_a_mac_is_served_at_once_whatever_the_router(world: World) -> None:
    world.write(f'lan = "approved"\nlan_networks = ["{PLACE}"]\n')
    lan = world.service()
    for mac in (None, MAC, OTHER):
        world.scan = Scan((home(mac=mac),))
        await lan.tick()
        assert world.server.listening == SERVED
    assert world.asks == [] and lan.warnings() is None


async def test_a_refuted_router_that_is_hidden_stays_refuted(world: World) -> None:
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    lan = world.service()
    hidden = home(router=None)  # a VPN takes the default route
    for seen in (home(mac=OTHER), hidden, home(mac=None), hidden, home(mac=OTHER)):
        world.scan = Scan((seen,))
        await lan.tick()
        await world.pass_time(lan, 30)
        assert world.server.listening == set(), seen
    world.scan = Scan((home(),))
    await lan.tick()
    assert world.server.listening == SERVED


async def test_a_refuted_router_is_forgotten_with_its_address(world: World) -> None:
    second = "192.168.77.0/24 via 192.168.77.254 at 02:00:5e:00:53:07"
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}", "{second}"]\n')
    world.scan = Scan((home(mac=OTHER),))
    lan = world.service()
    await lan.tick()
    world.scan = Scan((home(mac=None, router="192.168.77.254"),))
    await lan.tick()
    await world.pass_time(lan, 10)
    assert world.server.listening == SERVED


async def test_another_change_of_the_config_forgives_no_router(world: World) -> None:
    approved = f'lan = "approved"\nlan_networks = ["{HOME}"]\n'
    world.write(approved)
    world.scan = Scan((home(mac=OTHER),))
    lan = world.service()
    await lan.tick()
    world.write(f'{approved}lan_name = "box.example"\n')
    world.scan = Scan((home(mac=None),))
    await lan.tick()
    await world.pass_time(lan, 30)
    assert world.server.listening == set()


async def test_a_network_approved_with_its_router_hidden_is_served_when_it_shows(world: World) -> None:
    world.write('lan = "approved"\nlan_networks = ["192.168.77.0/24 via any"]\n')  # as `expose lan` writes it
    lan = world.service()
    for seen in (home(router=None), home(), home(mac=None), home(mac=OTHER)):
        world.scan = Scan((seen,))
        await lan.tick()
        assert world.server.listening == SERVED, seen


async def test_a_new_approval_forgives_a_refuted_router(world: World) -> None:
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    world.scan = Scan((home(mac=OTHER),))
    lan = world.service()
    await lan.tick()
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}", "{PLACE} at {OTHER}"]\n')
    world.scan = Scan((home(mac=None),))
    await lan.tick()
    await world.pass_time(lan, 10)
    assert world.server.listening == SERVED


async def test_what_a_removed_approval_confirmed_is_confirmed_anew(world: World) -> None:
    world.write(f'lan = "approved"\nlan_networks = ["{PLACE}"]\n')
    world.scan = Scan((home(mac=None),))
    lan = world.service()
    await lan.tick()
    assert world.server.listening == SERVED
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    await lan.tick()
    assert world.server.listening == set()
    await world.pass_time(lan, 10)
    assert world.server.listening == SERVED


RANGE = "192.168.77.0/24 via any"


@pytest.mark.parametrize("mac", [OTHER, None])
async def test_a_range_that_is_removed_leaves_nothing_open_on_trust(world: World, mac: str | None) -> None:
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    world.scan = Scan((home(mac=None),))
    lan = world.service()
    await lan.tick()
    await world.pass_time(lan, 10)  # the router was waited for already, before the range
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}", "{RANGE}"]\n')
    world.scan = Scan((home(mac=mac),))
    await lan.tick()
    assert world.server.listening == SERVED and lan.warnings() is None
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    await lan.tick()
    assert world.server.listening == set()
    await world.pass_time(lan, 10)
    assert world.server.listening == (set() if mac else SERVED)


async def told_after(world: World, before: str, after: str) -> list[str]:
    world.write(before)
    lan = world.service()
    await lan.tick()
    world.write(after)
    await lan.tick()
    return [text.partition("exposes: ")[2].partition(". If you")[0] for _, text in world.told]


NONE_YET, EVERY = 'lan = "approved"\n', 'lan = "private"\n'
WIDER = "LAN mode now serves every private network this machine joins, cafés and hotels too"


RANGE_TOLD = "address range approved, on any router: 192.168.77.0/24"


@pytest.mark.parametrize(
    ("before", "after", "told"),
    [
        ("", EVERY, [f"LAN mode turned on; {WIDER}"]),  # one notice for both
        (NONE_YET, EVERY, [WIDER]),
        (EVERY, NONE_YET, []),
        (EVERY, f'{NONE_YET}lan_networks = ["{HOME}"]\n', [f"network approved: {HOME}"]),
        (NONE_YET, f'{NONE_YET}lan_networks = ["{PLACE}"]\n', [f"network approved: {PLACE}"]),
        (f'{NONE_YET}lan_networks = ["{HOME}"]\n', f'{NONE_YET}lan_networks = ["{PLACE}"]\n',
         [f"network approved: {PLACE}"]),  # the MAC address is not checked any more
        (f'{NONE_YET}lan_networks = ["{PLACE}"]\n', f'{NONE_YET}lan_networks = ["{HOME}"]\n', []),  # it is now
        (EVERY, f'{NONE_YET}lan_networks = ["{RANGE}"]\n', [RANGE_TOLD]),
        (f'{NONE_YET}lan_networks = ["{HOME}"]\n', f'{NONE_YET}lan_networks = ["{HOME}", "{RANGE}"]\n', [RANGE_TOLD]),
        (f'{NONE_YET}lan_networks = ["{RANGE}"]\n', f'{NONE_YET}lan_networks = ["{HOME}"]\n', []),
        (f'{NONE_YET}lan_networks = ["{RANGE}"]\n', f'{NONE_YET}lan_networks = ["{RANGE}", "{PLACE}"]\n', []),
        (f'{NONE_YET}lan_networks = ["{RANGE}"]\n', NONE_YET, []),
    ],
)  # fmt: skip
async def test_what_widens_is_told(world: World, before: str, after: str, told: list[str]) -> None:
    assert await told_after(world, before, after) == told


async def test_a_removed_wildcard_is_said_until_restart(world: World) -> None:
    world.write('lan = "approved"\n')
    lan = world.service(covered={"127.0.0.1", "0.0.0.0"})  # noqa: S104
    await lan.tick()
    assert lan.warnings() == ["0.0.0.0 is still served until muxtower restarts"]


async def test_host_header_check(world: World) -> None:
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\nlan_name = "Box.Example"\n')
    lan = world.service()
    await lan.tick()
    assert lan.guards("192.168.77.20") and not lan.guards("127.0.0.1")
    for good in ("192.168.77.20:8731", "192.168.77.20", "build-box.local:8731", "BUILD-BOX.LOCAL.:8731", "box.example"):
        assert lan.host_allowed(good), good
    for bad in ("evil.example:8731", "build-box.local:80", "192.168.77.20:8732", "", None, "build-box.local:x"):
        assert not lan.host_allowed(cast(Any, bad)), bad


async def test_any_unforeseen_failure_fails_closed(world: World) -> None:
    import asyncio

    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    lan = world.service()
    await lan.tick()
    assert world.server.listening == {"192.168.77.20"}
    world.scan = RuntimeError("a parser met output it never saw")
    loop = asyncio.create_task(lan.run_loop())
    await asyncio.sleep(0.1)
    loop.cancel()
    assert world.server.listening == set()
    assert lan.warnings() == ["LAN mode is off: its check failed"]


async def test_kept_with_an_unknown_router_only_after_an_approved_match(world: World) -> None:
    world.write('lan = "private"\n')  # bound with no router check at all
    lan = world.service()
    await lan.tick()
    assert world.server.listening == {"192.168.77.20"}
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    world.scan = Scan((home(mac=None),))
    await lan.tick()
    assert world.server.listening == set()  # never matched an approval: not kept on trust
