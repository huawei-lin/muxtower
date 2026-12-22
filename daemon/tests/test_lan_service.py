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
from muxtower.lan.scan import Interface, Scan
from muxtower.lan.service import NOTIFIED_FILE, LanPorts, LanService

MAC = "02:00:5e:00:53:01"
HOME = f"192.168.77.0/24 via 192.168.77.1 at {MAC}"


def home(mac: str | None = MAC) -> Interface:
    return Interface("eth0", True, (IPv4Interface("192.168.77.20/24"),), IPv4Address("192.168.77.1"), mac)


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
        self.probes: list[tuple[str, str]] = []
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
            probe=lambda gw, src: self.probes.append((str(gw), str(src))),
            clock=lambda: self.now,
        )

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
    assert len(world.told) == 1 and "any private network" in world.told[0][1]
    assert world.inbox == [1]  # the app's Todo list is told it changed
    await lan.tick()
    assert len(world.told) == 1
    world.write('lan = "approved"\n')  # narrowing: nothing to tell
    await lan.tick()
    assert len(world.told) == 1
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    await lan.tick()
    assert len(world.told) == 2 and f"network approved: {HOME}" in world.told[1][1]


async def test_an_unknown_router_is_probed_at_once_after_it_was_known_then_once_a_minute(world: World) -> None:
    world.write(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    lan = world.service()
    await lan.tick()
    world.scan = Scan((home(mac=None),))  # the ARP entry expired, or the link changed
    await lan.tick()
    assert world.probes == [("192.168.77.1", "192.168.77.20")]
    assert world.server.listening == {"192.168.77.20"}  # stayed bound: a missing MAC closes nothing
    await lan.tick()
    assert len(world.probes) == 1  # within the minute
    world.now += 61
    await lan.tick()
    assert len(world.probes) == 2
    world.scan = Scan((home(mac="02:00:5e:00:53:99"),))  # another router at the same address
    await lan.tick()
    assert world.server.listening == set()
    assert "router changed or not identified" in (lan.warnings() or [""])[0]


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
