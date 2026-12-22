"""macOS: the router's MAC address from `scutil`'s made-up answers when `arp` tells none, and nothing ever sent."""

import socket
import subprocess
import sys
from ipaddress import IPv4Address
from pathlib import Path
from typing import Any, cast

import pytest

from muxtower.cli import lan_view
from muxtower.config import load_settings
from muxtower.lan.commands import CommandFailed, CommandTimeout, Run, ScanError, run_command
from muxtower.lan.config import LanConfig, Mode
from muxtower.lan.identify import Ports, identify
from muxtower.lan.live import LanServer
from muxtower.lan.networks import mac_address, parse_network
from muxtower.lan.plan import plan
from muxtower.lan.router import Lookup, Unknown, mac_router, router_probe
from muxtower.lan.scan import scan
from muxtower.lan.service import LanPorts, LanService
from muxtower.lan.services import SCUTIL, SHOW, Services, parse

GATEWAY, OWN = IPv4Address("192.168.77.1"), IPv4Address("192.168.77.20")
MAC, OTHER = "02:00:5e:00:53:01", "02:00:5e:00:53:63"


def service(
    number: int, interface: str = "en0", router: str = "192.168.77.1", mac: str = "2:0:5e:0:53:1",
    own: str = "192.168.77.20",
) -> str:  # fmt: skip
    return f"""  State:/Network/Service/0A1B2C3D-0000-4000-8000-{number:012}/IPv4 : <dictionary> {{
    ARPResolvedHardwareAddress : {mac}
    ARPResolvedIPAddress : {router}
    AdditionalRoutes : <array> {{
      0 : <dictionary> {{
        DestinationAddress : {own}
        SubnetMask : 255.255.255.255
      }}
    }}
    Addresses : <array> {{
      0 : {own}
    }}
    ConfirmedInterfaceName : {interface}
    InterfaceName : {interface}
    NetworkSignature : IPv4.Router={router};IPv4.RouterHardwareAddress={mac}
    NetworkSignatureHash : <data> 0x0a1b2c3d
    Router : {router}
    SubnetMasks : <array> {{
      0 : 255.255.255.0
    }}
  }}
"""


VPN = """  State:/Network/Service/0A1B2C3D-0000-4000-8000-000000000099/IPv4 : <dictionary> {
    Addresses : <array> {
      0 : 198.51.100.7
    }
    InterfaceName : utun4
    Router : 198.51.100.1
  }
"""


def store(*services: str) -> str:
    return "<dictionary> {\n" + "".join(services) + "}\n"


# What macOS 27 has `arp` tell a program it keeps the table from, for a router that Terminal's shows.
HIDDEN = CommandFailed("exit 1", "192.168.77.1 (192.168.77.1) -- no entry\n")


def tools(arp: str | Exception, told: str | Exception) -> Run:
    def run(argv: list[str], stdin: str = "", /) -> str:
        answer = arp
        if argv == ["/usr/sbin/scutil"]:
            assert stdin == "show State:/Network/Service/[^/]+/IPv4 pattern\n"
            answer = told
        if isinstance(answer, Exception):
            raise answer
        return answer

    return run


def look(arp: str | Exception, told: str | Exception) -> Lookup:
    run = tools(arp, told)
    return mac_router(GATEWAY, "en0", (OWN,), run, Services(run))


def test_a_router_macos_hides_from_arp_is_read_from_its_configuration() -> None:
    """`arp` says "no entry" for a router that is in the table: macOS keeps the table from this program."""
    assert look(HIDDEN, store(VPN, service(1))) == Lookup(MAC)


ARP = "? (192.168.77.1) at {} on en0 ifscope [ethernet]\n"


@pytest.mark.parametrize(
    "arp",
    [HIDDEN, ARP.format("(incomplete)"), CommandFailed("exit 1"), CommandTimeout("slow"), ScanError("cannot run"),
     ARP.format("2:0:0:0:0:0"), ARP.format("2:0:5e:0:53:63").replace("en0", "en1")],
)  # fmt: skip
def test_whatever_kept_arp_from_telling_the_configuration_is_read(arp: str | Exception) -> None:
    assert look(arp, store(service(1))) == Lookup(MAC)


def test_what_arp_tells_wins_and_nothing_more_is_read() -> None:
    assert look(ARP.format("2:0:5e:0:53:63"), AssertionError("read all the same")) == Lookup(OTHER)


@pytest.mark.parametrize(
    "services",
    [
        [],
        [VPN],
        [service(1, interface="en7")],
        [service(1, router="192.168.77.254")],
        [service(1, own="192.168.77.99")],  # what it knew under another address: maybe another network
        # Each has a part of it, none all of it.
        [service(1, interface="en7"), service(2, router="192.168.77.254"), service(3, own="192.168.77.99")],
        [service(1), service(2, mac="2:0:5e:0:53:63")],  # no knowing which
        [service(1), service(2, mac="?")],
        [service(1, mac="2:0:0:0:0:0")],  # what macOS shows for an address it hides
        [service(1).replace("    ARPResolvedHardwareAddress : 2:0:5e:0:53:1\n", "")],
        [service(1).replace("    InterfaceName : en0\n", "")],
    ],
)
def test_only_a_service_that_matches_in_full_tells(services: list[str]) -> None:
    assert look(HIDDEN, store(*services)) == Lookup(why=Unknown.NO_ENTRY)


def test_services_that_agree_tell() -> None:
    assert look(HIDDEN, store(service(1), service(2), service(3, interface="en7", mac="2:0:5e:0:53:63"))) == Lookup(MAC)


@pytest.mark.parametrize(
    "told",
    ["", "  No such key\n", "}\n}\n", store(service(1))[:-20], "<dictionary> {\n  a : <array> {\n", "\ufffd\x00",
     CommandTimeout("slow"), CommandFailed("exit 1", "x"), ScanError("cannot run")],
)  # fmt: skip
def test_an_answer_that_cannot_be_read_is_an_unknown_router_not_a_failed_scan(told: str | Exception) -> None:
    assert look(HIDDEN, told) == Lookup(why=Unknown.NO_ENTRY)


# A mesh VPN beside Wi-Fi, laid out as `scutil` prints it. The VPN's routes name the LAN's subnet and its interface.
MESH = """  State:/Network/Service/0A1B2C3D-0000-4000-8000-000000000098/IPv4 : <dictionary> {
    AdditionalRoutes : <array> {
      0 : <dictionary> {
        DestinationAddress : 192.168.77.0
        SubnetMask : 255.255.255.0
      }
      1 : <dictionary> {
        DestinationAddress : 192.168.77.1
        SubnetMask : 255.255.255.255
      }
    }
    Addresses : <array> {
      0 : 100.64.0.7
    }
    ExcludedRoutes : <array> {
      0 : <dictionary> {
        DestinationAddress : 192.168.77.0
        InterfaceName : en0
        SubnetMask : 255.255.255.0
      }
    }
    InterfaceName : utun4
    Router : 100.64.0.7
    ServerAddress : 127.0.0.1
    SubnetMasks : <array> {
      0 : 255.255.255.255
    }
  }
"""


def test_a_route_inside_a_service_names_neither_its_interface_nor_its_router() -> None:
    wifi = service(1)
    assert [s.interface for s in parse(store(MESH, wifi))] == ["en0"]  # the VPN's names no router it resolved
    for services in ((MESH, wifi), (wifi, MESH)):
        assert look(HIDDEN, store(*services)) == Lookup(MAC)
    assert look(HIDDEN, store(MESH)) == Lookup(why=Unknown.NO_ENTRY)
    # Were the VPN's own router resolved too, it would still be its own, not that of the route's interface.
    resolved = "    ARPResolvedHardwareAddress : 2:0:5e:0:53:63\n    ARPResolvedIPAddress : 192.168.77.1\n"
    assert look(
        HIDDEN, store(MESH.replace("    InterfaceName : utun4\n", resolved + "    InterfaceName : utun4\n"))
    ) == (Lookup(why=Unknown.NO_ENTRY))


IFCONFIG = """en0: flags=8863<UP> mtu 1500
	ether 02:00:5e:00:53:20
	inet 192.168.77.20 netmask 0xffffff00 broadcast 192.168.77.255
en7: flags=8863<UP> mtu 1500
	ether 02:00:5e:00:53:21
	inet 10.20.30.40 netmask 0xffffff00 broadcast 10.20.30.255
utun9: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1400
	inet 10.250.0.7 --> 10.250.0.1 netmask 0xffffffff
"""
# A Mac with a VPN always on: its default route comes first and is the one in use.
NETSTAT = """Destination        Gateway            Flags               Netif Expire
default            10.250.0.1         UGScg               utun9
default            192.168.77.1       UGScIg                en0
default            10.20.30.1         UGScIg                en7
"""
OFFICE = service(2, "en7", "10.20.30.1", "2:0:5e:0:53:63", "10.20.30.40")


class Mac:
    """What a program that macOS keeps the ARP table from sees: `arp` exits 1 with "no entry" and an empty stderr,
    and the network configuration has the router. Opening a socket fails the test."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, told: str) -> None:
        self.ran: list[tuple[str, ...]] = []
        self.told = told
        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setattr(subprocess, "run", self.run)

        def no_socket(*_: object, **__: object) -> None:
            raise AssertionError("a socket was opened")

        for name in ("socket", "create_connection", "getaddrinfo"):
            monkeypatch.setattr(socket, name, no_socket)

    def run(self, argv: list[str], **given: Any) -> subprocess.CompletedProcess[str]:
        self.ran.append(tuple(argv))
        assert given["env"]["LC_ALL"] == "C" and given["timeout"] == 3 and not given.get("shell")
        if argv[0] == "/usr/sbin/arp":
            raise subprocess.CalledProcessError(1, argv, f"{argv[2]} ({argv[2]}) -- no entry\n", "")
        assert given["input"] == (SHOW if argv == SCUTIL else "")
        out = {"/sbin/ifconfig": IFCONFIG, "/usr/sbin/netstat": NETSTAT, "/usr/sbin/scutil": self.told}[argv[0]]
        return subprocess.CompletedProcess(argv, 0, out if argv[1:2] != ["--get"] else "build-box\n")

    def tools(self) -> set[str]:
        return {argv[0].rsplit("/", 1)[1] for argv in self.ran}


def test_a_vpns_default_route_first_is_not_the_lans_router(monkeypatch: pytest.MonkeyPatch) -> None:
    vpn = service(3, "utun9", "10.250.0.1", "2:0:5e:0:53:7", "10.250.0.7")
    Mac(monkeypatch, store(vpn, service(1)))
    found = {i.name: i for i in scan().interfaces}
    assert (found["en0"].gateway, found["en0"].mac) == (GATEWAY, MAC)
    assert found["utun9"].mac is None and not found["utun9"].usable
    approved = LanConfig(
        Mode.APPROVED, tuple(n for n in [parse_network(f"192.168.77.0/24 via {GATEWAY} at {MAC}")] if n)
    )
    for config in (approved, LanConfig(Mode.PRIVATE)):
        served = plan(scan(), config, set(), set()).open
        assert "192.168.77.20" in served and "10.250.0.7" not in served


def test_the_configuration_is_read_once_a_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    mac = Mac(monkeypatch, store(service(1), OFFICE))
    assert [(i.name, i.mac) for i in scan().usable()] == [("en0", MAC), ("en7", OTHER)]
    assert mac.ran.count(tuple(SCUTIL)) == 1


class Server:
    ready = started = True

    def __init__(self) -> None:
        self.listening: set[str] = set()

    def bound(self) -> set[str]:
        return set(self.listening)

    def check(self) -> None: ...

    async def add(self, address: str, port: int) -> None:
        self.listening.add(address)

    def remove(self, address: str) -> None:
        self.listening.discard(address)


@pytest.mark.parametrize("told", [store(service(1)), ""])
async def test_on_macos_the_daemon_only_reads(told: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    now = [1000.0]
    file = tmp_path / "config.toml"
    file.write_text(f'lan = "approved"\nlan_networks = ["192.168.77.0/24 via 192.168.77.1 at {MAC}"]\n')
    mac = Mac(monkeypatch, told)
    ports = LanPorts(clock=lambda: now[0])
    lan, server = LanService(file, 8731, tmp_path / "state", ports=ports), Server()
    lan.attach(cast(LanServer, server), {"127.0.0.1"}, [])
    await lan.tick()
    assert server.listening == ({"192.168.77.20"} if told else set())  # confirmed at once, or waited for
    for _ in range(6):
        now[0] += lan._pause()
        await lan.tick()
    assert server.listening == {"192.168.77.20"} and mac.tools() == {"ifconfig", "netstat", "arp", "scutil"}
    mac.told = store(service(1, mac="2:0:5e:0:53:63"))  # another router there: closed as when `arp` tells it
    await lan.tick()
    assert server.listening == set() and MAC in file.read_text() and OTHER not in file.read_text()


@pytest.mark.parametrize("told", [store(service(1), OFFICE), ""])
def test_on_macos_the_commands_only_read_and_once(told: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    file = tmp_path / "config.toml"
    file.write_text(f'lan = "approved"\nlan_networks = ["192.168.77.0/24 via 192.168.77.1 at {MAC}"]\n')
    settings = load_settings(config_file=file, env={}, overrides={"port": 8731, "state_dir": tmp_path / "s"})
    mac = Mac(monkeypatch, told)
    lines = lan_view.lan_status(settings)
    assert "LAN: http://192.168.77.20:8731" in lines  # not whether it listens: that would take a connection
    assert mac.tools() == {"ifconfig", "netstat", "arp", "scutil"}
    assert [argv[0] for argv in mac.ran].count("/sbin/ifconfig") == 1  # no waiting for an answer nobody asked for


def test_only_linux_asks_the_router() -> None:
    assert router_probe("darwin") is None and router_probe("linux") is not None
    run = tools(HIDDEN, "")
    found = scan("darwin", run=lambda argv, stdin="": {"/sbin/ifconfig": IFCONFIG, "/usr/sbin/netstat": NETSTAT}.get(
        argv[0]) or run(argv, stdin))  # fmt: skip
    assert identify(found, Ports(probe=None)) is found


def test_the_address_macos_shows_for_a_hidden_one_is_none() -> None:
    assert mac_address("2:0:0:0:0:0") is None and mac_address("02:00:00:00:00:01") == "02:00:00:00:00:01"


def test_a_command_reads_what_it_is_given_and_nothing_else() -> None:
    echo = [sys.executable, "-c", "import sys; print(repr(sys.stdin.read()))"]
    assert run_command(echo, "show it") == "'show it'\n"
    assert run_command(echo) == "''\n"  # never the terminal's
    raw = [sys.executable, "-c", r"import sys; sys.stdout.buffer.write(b'\xff')"]
    assert run_command(raw) == "\ufffd"
