"""`muxtower expose lan` (LAN mode) and `muxtower pair` with it, on made-up networks: build-box on 192.168.77.0/24
at home, 10.20.30.0/24 at the office, a cable on 10.9.0.0/24, a WireGuard tunnel."""

import argparse
import json
import os
import stat
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest

from muxtower.cli import expose, expose_lan, lan_ask, lan_view, pair
from muxtower.cli.client import LocalDaemon
from muxtower.config import load_settings
from muxtower.lan.commands import ScanError
from muxtower.lan.config import ConfigUnreadable, LanConfig, read
from muxtower.lan.identify import Ports
from muxtower.lan.networks import Network, parse_network
from muxtower.lan.plan import Place, plan
from muxtower.lan.router import Sent, Unknown
from muxtower.lan.scan import Interface, Scan, scan

MAC = "02:00:5e:00:53:01"
PLACE = "192.168.77.0/24 via 192.168.77.1"
HOME = f"{PLACE} at {MAC}"
OFFICE = "10.20.30.0/24 via 10.20.30.1 at 02:00:5e:00:53:02"


NAME, ADDRESS = "http://build-box.local:8731", "http://192.168.77.20:8731"
ON = f"LAN is on: {NAME} (also {ADDRESS})"
TRUSTED = "Plain HTTP, so use it on networks you trust."
NEXT = f"{TRUSTED} Next: muxtower pair"
EVERY = "LAN is on, on every network"
PLAIN = "LAN is plain HTTP."
UNTRUSTED = "Plain HTTP: on Wi-Fi you don't control, others could read your token and control your sessions."
BACK = "Back to one network: muxtower expose lan --this-network"
QUESTION = [
    "Which networks should muxtower be on?",
    "  1. Only this network (192.168.77.0/24)",
    "  2. This address range, wherever it appears (192.168.77.0/24). On another network using the same addresses,",
    "     others could read your token and control your sessions.",
    "  3. Every network, always. LAN is plain HTTP: on other Wi-Fi (cafés, hotels), others could read your token",
    "     and control your sessions.",
]
UNCONFIRMED = "Couldn't confirm the router, so any network with these same addresses counts as this one."
NO_ROUTER = "No router seen here, so any network with these same addresses counts as this one."
ROUTER_LATER = "To end that, with the router in sight: muxtower expose lan --this-network"


def home(mac: str | None = MAC, why: Unknown | None = None) -> Interface:
    return Interface("eth0", True, (IPv4Interface("192.168.77.20/24"),), IPv4Address("192.168.77.1"), mac, why)


def hidden() -> Interface:
    """Home while a VPN has the default route."""
    return Interface("eth0", True, (IPv4Interface("192.168.77.20/24"),), None, None)


def office() -> Interface:
    return Interface("wlan0", True, (IPv4Interface("10.20.30.40/24"),), IPv4Address("10.20.30.1"), "02:00:5e:00:53:02")


def cable() -> Interface:
    return Interface("eth1", True, (IPv4Interface("10.9.0.2/24"),), None, None)


def tunnel() -> Interface:
    return Interface("wg0", False, (IPv4Interface("10.66.0.2/32"),), None, None)


def scan_darwin(arp: str, routes: str = "default            192.168.77.168     UGScg                 en0\n") -> Scan:
    answers = {
        "/sbin/ifconfig": "en0: flags=8863<UP> mtu 1500\n\tether 02:00:5e:00:53:20\n"
        "\tinet 192.168.77.21 netmask 0xffffff00 broadcast 192.168.77.255\n",
        "/usr/sbin/netstat": routes,
        "/usr/sbin/arp": arp,
        "/usr/sbin/scutil": "",
    }
    return scan("darwin", run=lambda argv, stdin="": answers[argv[0]])


class Machine:
    def __init__(self, tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp = tmp
        self.file = tmp / "config.toml"
        self.scans: list[Scan] = [Scan((home(),))]
        self.probes: list[tuple[str, str]] = []
        self.name: str | None = "build-box.local"
        self.asked: list[str] = []
        for module in (expose_lan, lan_view):
            monkeypatch.setattr(module, "scan", self.scan)
            monkeypatch.setattr(module, "local_name", lambda: self.name)
        self.now = 0.0
        monkeypatch.setattr(
            lan_view, "router_ports", lambda: Ports(self.scan, self.probe, self.sleep, lambda: self.now)
        )
        monkeypatch.setattr(lan_view, "_listening", lambda address, port: " (not listening yet)")
        self.running = True
        monkeypatch.setattr(LocalDaemon, "running", lambda _: self.running)

    def probe(self, gateway: IPv4Address, source: IPv4Address) -> Sent:
        self.probes.append((str(gateway), str(source)))
        return Sent.SENT

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def scan(self) -> Scan:
        return self.scans[0] if len(self.scans) == 1 else self.scans.pop(0)

    def daemon(self, **overrides: Any) -> LocalDaemon:
        settings = load_settings(
            config_file=self.file, env={}, overrides={"port": 8731, "state_dir": self.tmp / "s", **overrides}
        )
        return LocalDaemon(settings)

    def lan(self, *flags: str, tty: bool = False, answers: tuple[str, ...] = (), **overrides: Any) -> int:
        self.asked = []
        given = list(answers)

        def ask(question: str) -> str:
            self.asked.append(question)
            if not given:
                raise EOFError
            return given.pop(0)

        on = set(flags)
        args = argparse.Namespace(
            via="lan", ip=None, all=False, off="--off" in on, forget="--forget" in on, name=None, no_router_network=[],
            approved=bool({"--approved", "--this-network"} & on),
            any_private=bool({"--any-private", "--any-network"} & on), this_range="--this-range" in on,
        )  # fmt: skip
        if "--name" in flags:
            args.name = flags[flags.index("--name") + 1]
        if "--no-router-network" in flags:
            args.no_router_network = [flags[flags.index("--no-router-network") + 1]]
        return expose_lan.cmd_lan(args, self.daemon(**overrides), interactive=tty, ask=ask)

    def config(self) -> str:
        return self.file.read_text()


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Machine:
    return Machine(tmp_path, monkeypatch)


def said(capsys: Any) -> list[str]:
    out, err = capsys.readouterr()
    assert err == ""
    return str(out).splitlines()


def test_first_run_approves_this_network(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    machine.file.write_text("# mine\nport = 8731\n[listen]\n")
    machine.file.chmod(0o640)
    assert machine.lan() == 0
    assert said(capsys) == [ON, NEXT] and machine.probes == []
    assert 'lan = "approved"\n' in machine.config() and f'lan_networks = ["{HOME}"]' in machine.config()
    assert "# mine\nport = 8731\n[listen]" in machine.config()
    assert stat.S_IMODE(machine.file.stat().st_mode) == 0o640
    assert not [p for p in machine.tmp.iterdir() if p.name.startswith(".config.toml.")]  # no temp file left


def test_without_a_name_the_address_is_said(machine: Machine, capsys: Any) -> None:
    machine.name = None
    assert machine.lan() == 0
    assert said(capsys) == [f"LAN is on: {ADDRESS}", NEXT]


def test_a_new_network_is_approved_on_rerun(machine: Machine, capsys: Any) -> None:
    machine.lan()
    machine.scans = [Scan((office(),))]
    said(capsys)
    for _ in range(2):  # the second time changes nothing and says the same
        assert machine.lan() == 0
        assert said(capsys) == [f"LAN is on: {NAME} (also http://10.20.30.40:8731)", NEXT]
        assert read(machine.file).networks == tuple(n for n in map(parse_network, (HOME, OFFICE)) if n)


def test_an_unknown_router_is_asked_for_then_approved_by_its_mac(machine: Machine, capsys: Any) -> None:
    machine.file.write_text('extra_hosts = ["192.168.77.20"]\n')
    machine.scans = [Scan((home(None, Unknown.NO_ENTRY),)), Scan((home(None, Unknown.INCOMPLETE),)), Scan((home(),))]
    assert machine.lan() == 0
    assert machine.probes == [("192.168.77.1", "192.168.77.20")] and HOME in machine.config()
    assert said(capsys) == [ON, NEXT]
    assert "extra_hosts" not in machine.config()  # LAN mode serves it now


@pytest.mark.parametrize("why", [*Unknown, None])
def test_a_router_that_cannot_be_read_refuses_nothing(machine: Machine, capsys: Any, why: Unknown | None) -> None:
    """Whoever asks for LAN gets it, with one line about it."""
    machine.file.write_text('extra_hosts = ["192.168.77.20"]\n')
    machine.scans = [Scan((home(None, why),))]
    assert machine.lan() == 0
    assert said(capsys) == [ON, UNCONFIRMED, NEXT]
    assert machine.now <= 4 and [str(n) for n in read(machine.file).networks] == [PLACE]
    assert "extra_hosts" not in machine.config()
    assert list(plan(Scan((home(None),)), read(machine.file), {"127.0.0.1"}, set()).open) == ["192.168.77.20"]


def test_no_entry_without_a_mac_goes_beside_one_with_it(machine: Machine, capsys: Any) -> None:
    machine.file.write_text(f'extra_hosts = ["192.168.77.20"]\nlan = "approved"\nlan_networks = ["{HOME}"]\n')
    machine.scans = [Scan((home(None, Unknown.NO_ENTRY),))]
    assert machine.lan() == 0
    assert [str(n) for n in read(machine.file).networks] == [HOME]
    # The daemon serves it by itself only after a while: the fixed listener stays until the router is confirmed.
    assert "192.168.77.20" in machine.config()
    assert said(capsys) == [f"LAN is on: {ADDRESS} (fixed listener)", NEXT]
    machine.file.write_text(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    assert machine.lan() == 0 and said(capsys) == [ON, NEXT]


def test_the_mac_replaces_the_entry_without_it_once_read(machine: Machine, capsys: Any) -> None:
    machine.scans = [Scan((home(None),))]
    machine.lan()
    machine.scans = [Scan((home(),))]
    said(capsys)
    assert machine.lan() == 0 and said(capsys) == [ON, NEXT]
    assert [str(n) for n in read(machine.file).networks] == [HOME]


def test_with_no_daemon_it_says_saved_and_how_to_start(machine: Machine, capsys: Any) -> None:
    machine.running = False
    saved = "Saved: LAN will be on for {} when muxtower runs for this user."
    start = "Nothing is running now. Start it: muxtower serve (or muxtower setup, for a service)"
    machine.scans = [Scan((home(None, Unknown.NO_ENTRY),))]
    assert machine.lan() == 0
    assert said(capsys) == [saved.format("192.168.77.0/24"), UNCONFIRMED, TRUSTED, start]
    machine.scans = [Scan((home(),))]
    assert machine.lan() == 0
    assert said(capsys) == [saved.format("192.168.77.0/24"), TRUSTED, start]
    assert machine.lan("--any-private") == 0
    assert said(capsys) == [saved.format("every network"), UNTRUSTED, start, BACK]


def test_any_private_asks_no_router(machine: Machine, capsys: Any) -> None:
    machine.scans = [Scan((home(None),))]
    assert machine.lan("--any-private") == 0
    assert machine.probes == [] and 'lan = "private"' in machine.config() and "lan_networks" not in machine.config()
    assert said(capsys) == [f"{EVERY}: {NAME} (also {ADDRESS})", f"{UNTRUSTED} Next: muxtower pair", BACK]
    machine.scans = [Scan(())]
    assert machine.lan() == 0  # the mode stays
    assert said(capsys) == [f"{EVERY}. This machine is on none now.", UNTRUSTED, BACK]


def modes(machine: Machine) -> tuple[str, list[str]]:
    config = read(machine.file)
    return str(config.mode), [str(n) for n in config.networks]


BOTH = f'lan = "private"\nlan_networks = ["{OFFICE}"]\n'  # every network, and one approved before
ALL_ON = [f"{EVERY}: {NAME} (also {ADDRESS})", f"{PLAIN} Next: muxtower pair", BACK]


@pytest.mark.parametrize(
    ("config", "answers", "asked", "mode"),
    [
        ("", ("",), ["[1]"], "approved"),
        ("", ("1",), ["[1]"], "approved"),
        ("", (" 3 ",), ["[1]"], "private"),
        ("", ("yes", "3"), ["[1]"] * 2, "private"),
        ("", ("yes", "4", "3"), ["[1]"] * 2, "approved"),  # two answers that are none
        ("", (), ["[1]"], "approved"),  # the end of input
        ('lan = "approved"\n', ("",), ["[1]"], "approved"),
        (BOTH, ("",), ["[3]"], "private"),
        (BOTH, ("x", "x"), ["[3]"] * 2, "private"),
        (BOTH, (), ["[3]"], "private"),
        (BOTH, ("1",), ["[3]"], "approved"),
    ],
)
def test_the_question(
    machine: Machine, capsys: Any, config: str, answers: tuple[str, ...], asked: list[str], mode: str
) -> None:
    machine.file.write_text(config)
    assert machine.lan(tty=True, answers=answers) == 0
    assert machine.asked == [f"Choice {default}: " for default in asked]
    kept = [OFFICE] if config == BOTH else []
    assert modes(machine) == (mode, kept if mode == "private" else [*kept, HOME])
    ended = [] if answers else [""]  # the prompt's line
    assert said(capsys) == [*QUESTION, *ended, *(ALL_ON if mode == "private" else [ON, NEXT])]


@pytest.mark.parametrize(
    "flags", [("--this-network",), ("--this-range",), ("--any-network",), ("--name", "box.example"), ("--forget",)]
)
def test_a_flag_is_not_asked_about(machine: Machine, flags: tuple[str, ...]) -> None:
    machine.lan(*flags, tty=True)
    assert machine.asked == []


@pytest.mark.parametrize(("config", "mode"), [("", "approved"), ('lan = "approved"\n', "approved"), (BOTH, "private")])
def test_without_a_terminal_the_mode_stays(machine: Machine, config: str, mode: str) -> None:
    machine.file.write_text(config)
    assert machine.lan() == 0
    assert machine.asked == [] and modes(machine)[0] == mode


def test_the_flags_and_their_old_names() -> None:
    parser = argparse.ArgumentParser()
    expose.add_expose_parser(parser.add_subparsers())
    for flags, approved, every in (
        (["--this-network"], True, False),
        (["--approved"], True, False),
        (["--any-network"], False, True),
        (["--any-private"], False, True),
        ([], False, False),
    ):
        args = parser.parse_args(["expose", "lan", *flags])
        assert (args.approved, args.any_private) == (approved, every)
    assert parser.parse_args(["expose", "lan", "--this-range"]).this_range
    for two in combinations(("--this-network", "--this-range", "--any-network"), 2):
        with pytest.raises(SystemExit):
            parser.parse_args(["expose", "lan", *two])


def test_back_to_approved_networks_always_works(machine: Machine, monkeypatch: Any, capsys: Any) -> None:
    limited = "LAN is limited to approved networks. {}: run this again on your network."

    def start(scan: Scan, extra: str = "") -> None:
        machine.file.write_text(f'{extra}lan = "private"\nlan_networks = ["{OFFICE}"]\n')
        machine.scans = [scan]

    start(Scan((home(),)))
    assert machine.lan("--this-network") == 0
    assert said(capsys) == [ON, NEXT] and modes(machine) == ("approved", [OFFICE, HOME])
    start(Scan((home(None, Unknown.TIMEOUT),)))
    assert machine.lan("--this-network") == 0
    assert said(capsys) == [ON, UNCONFIRMED, NEXT] and modes(machine) == ("approved", [OFFICE, PLACE])

    start(Scan(()), 'extra_hosts = ["10.1.1.1", "0.0.0.0"]\n')
    assert machine.lan("--this-network") == 0
    restart = "Restart muxtower: its old listener on every network (0.0.0.0) is open until then."
    assert said(capsys) == [limited.format("None here now"), restart] and modes(machine) == ("approved", [OFFICE])
    assert read(machine.file).extra_hosts == ("10.1.1.1",)  # 0.0.0.0 serves every network too
    start(Scan(()))
    assert machine.lan(tty=True, answers=("1",)) == 0
    assert "  1. Only networks you approve" in said(capsys) and modes(machine) == ("approved", [OFFICE])

    def broken() -> Scan:
        raise ScanError("ip timed out")

    start(Scan(()))
    monkeypatch.setattr(expose_lan, "scan", broken)
    assert machine.lan("--this-network") == 0
    assert said(capsys) == [limited.format("Cannot read this machine's networks: ip timed out")]
    assert modes(machine) == ("approved", [OFFICE])

    start(Scan((home(),)))

    def crash(*_: object) -> Scan:
        raise RuntimeError("made up")

    monkeypatch.setattr(expose_lan, "scan", machine.scan)
    monkeypatch.setattr(expose_lan, "identified", crash)
    with pytest.raises(RuntimeError):
        machine.lan("--this-network")
    assert modes(machine) == ("approved", [OFFICE])


RANGE = "192.168.77.0/24 via any"
RISK = "On another network using the same addresses, others could read your token and control your sessions."
RANGE_ON = f"LAN is on, wherever 192.168.77.0/24 is used: {NAME} (also {ADDRESS})"


def approve(machine: Machine, *networks: str, mode: str = "approved") -> None:
    machine.file.write_text(f'lan = "{mode}"\nlan_networks = {json.dumps(networks)}\n')


def test_a_range_by_flag_and_by_answer(machine: Machine, capsys: Any) -> None:
    machine.scans = [Scan((home(None),))]
    assert machine.lan("--this-range") == 0
    assert said(capsys) == [RANGE_ON, f"{RISK} {PLAIN} Next: muxtower pair", BACK]
    assert modes(machine) == ("approved", [RANGE]) and machine.probes == []
    for answers in (("2",), ("",), ("x", "x"), ()):  # chosen, then kept
        assert machine.lan(tty=True, answers=answers) == 0
        ended = [] if answers else [""]
        assert said(capsys) == [*QUESTION, *ended, RANGE_ON, f"{PLAIN} Next: muxtower pair", BACK]
        assert modes(machine) == ("approved", [RANGE])
    assert machine.asked == ["Choice [2]: "]
    assert machine.lan() == 0  # a script: nothing changes, no router is looked up
    assert said(capsys) == [RANGE_ON, f"{PLAIN} Next: muxtower pair", BACK]
    assert modes(machine) == ("approved", [RANGE]) and machine.probes == []
    machine.running = False
    assert machine.lan("--this-range") == 0
    assert said(capsys) == [
        "Saved: LAN will be on wherever 192.168.77.0/24 is used, when muxtower runs for this user.",
        f"{RISK} {PLAIN}",
        "Nothing is running now. Start it: muxtower serve (or muxtower setup, for a service)",
        BACK,
    ]
    machine.lan("--forget")
    assert modes(machine) == ("approved", [])


def test_a_range_keeps_the_router_s_approval_and_gives_it_back(machine: Machine, capsys: Any) -> None:
    approve(machine, HOME, OFFICE)
    assert machine.lan("--this-range") == 0
    assert modes(machine) == ("approved", [HOME, OFFICE, RANGE])
    capsys.readouterr()
    assert machine.lan("--this-network") == 0
    assert said(capsys) == [ON, NEXT] and modes(machine) == ("approved", [HOME, OFFICE])


def test_every_switch_between_the_three(machine: Machine) -> None:
    kinds = {
        "--this-network": ("approved", [HOME]),
        "--this-range": ("approved", [RANGE]),
        "--any-network": ("private", []),
    }
    for before in kinds:
        for after, (mode, networks) in kinds.items():
            machine.file.unlink(missing_ok=True)
            machine.lan(before)
            machine.lan(after)
            now, approved = modes(machine)
            assert now == mode and set(networks) <= set(approved), (before, after)
            assert (RANGE in approved) == (
                after == "--this-range" or (before, after) == ("--this-range", "--any-network")
            )


def test_back_from_a_range_always_works(machine: Machine, monkeypatch: Any, capsys: Any) -> None:
    other = "172.20.10.0/28 via any"
    limited = "LAN is limited to approved networks. {}: run this again on your network."
    gone = "No longer on by address range: 192.168.77.0/24, 172.20.10.0/28"
    approve(machine, RANGE, HOME, other)
    assert machine.lan("--this-network") == 0
    assert modes(machine) == ("approved", [HOME, other])  # the range elsewhere is another matter
    capsys.readouterr()
    for mode in ("approved", "private"):
        approve(machine, RANGE, HOME, other, mode=mode)
        machine.scans = [Scan(())]
        assert machine.lan("--this-network") == 0
        assert said(capsys) == [limited.format("None here now"), gone] and modes(machine) == ("approved", [HOME])
    approve(machine, RANGE, HOME, mode="private")
    assert machine.lan("--this-range") == 0  # no network to take the range of: limited all the same
    assert said(capsys) == [limited.format("None here now")] and modes(machine) == ("approved", [RANGE, HOME])
    assert machine.lan("--this-range") == 1 and "No private network here" in capsys.readouterr().err
    assert machine.lan(tty=True, answers=("2", "2")) == 1  # not offered here
    assert not [line for line in capsys.readouterr().out.splitlines() if line.startswith("  2.")]

    def broken() -> Scan:
        raise ScanError("ip timed out")

    monkeypatch.setattr(expose_lan, "scan", broken)
    approve(machine, RANGE, HOME, other)
    assert machine.lan("--this-network") == 0
    assert said(capsys) == [limited.format("Cannot read this machine's networks: ip timed out"), gone]
    assert modes(machine) == ("approved", [HOME])
    assert machine.lan(tty=True) == 1 and machine.asked == []  # nothing to narrow: not asked either


def test_two_networks_here_one_a_range(machine: Machine, capsys: Any) -> None:
    both = "10.20.30.0/24, 192.168.77.0/24"
    urls = f"{NAME} (also http://10.20.30.40:8731, {ADDRESS})"

    def run(*answers: str) -> list[str]:
        approve(machine, RANGE)
        machine.scans = [Scan((home(None), office()))]
        machine.probes.clear()
        assert machine.lan(tty=True, answers=answers) == 0
        assert machine.asked == ["Choice [as now]: "]
        return said(capsys)

    out = run("")
    assert f"  1. Only these networks ({both})" in out
    assert any(line.startswith(f"  2. These address ranges, wherever they appear ({both}).") for line in out)
    assert out[-4:] == [f"LAN is on: {urls}", "On any router: 192.168.77.0/24", f"{PLAIN} Next: muxtower pair", BACK]
    assert modes(machine) == ("approved", [RANGE, OFFICE]) and machine.probes == []  # each keeps its kind
    out = run("1")
    assert modes(machine) == ("approved", [PLACE, OFFICE]) and out[-3:] == [
        f"LAN is on: {urls}",
        UNCONFIRMED.replace(", so", " (192.168.77.0/24), so"),
        NEXT,
    ]
    out = run("2")
    assert modes(machine) == ("approved", [RANGE, "10.20.30.0/24 via any"])
    assert out[-3:] == [f"LAN is on, wherever {both} is used: {urls}", f"{PLAIN} Next: muxtower pair", BACK]


def test_off_every_network_the_default_is_what_enter_does(machine: Machine) -> None:
    for ranges, default in (((RANGE, OFFICE), "as now"), ((OFFICE,), "1")):
        approve(machine, *ranges)
        machine.scans = [Scan(())]
        machine.asked.clear()
        machine.lan(tty=True)
        assert machine.asked == [f"Choice [{default}]: "] and modes(machine) == ("approved", list(ranges))


def test_with_several_networks_the_reminder_names_the_one_it_is_about(machine: Machine, capsys: Any) -> None:
    machine.scans = [Scan((home(), cable()))]
    assert machine.lan() == 0
    assert "No router seen here (10.9.0.0/24), so any network with these same addresses counts as this one." in said(
        capsys
    )
    machine.scans = [Scan((home(None), office()))]
    machine.file.unlink()
    assert machine.lan() == 0
    told = "Couldn't confirm the router (192.168.77.0/24), so any network with these same addresses counts as this one."
    assert told in said(capsys)


def test_a_fixed_listener_is_handed_to_a_range(machine: Machine) -> None:
    machine.file.write_text('extra_hosts = ["192.168.77.20", "10.1.1.1"]\n')
    machine.scans = [Scan((home(None),))]
    assert machine.lan("--this-range") == 0
    assert read(machine.file).extra_hosts == ("10.1.1.1",)


@pytest.mark.parametrize(
    ("networks", "risk"),
    [
        (["192.168.77.0/24"], lan_ask.RISK),
        (["172.20.10.0/28"], lan_ask.IPHONE_RISK),
        (["192.168.1.0/24"], lan_ask.COMMON_RISK),
        (["192.168.188.0/24"], lan_ask.COMMON_RISK),
        (["192.168.1.128/25"], lan_ask.COMMON_RISK),  # part of a common one
        (["192.168.76.0/23"], lan_ask.COMMON_RISK),  # wider than a home's
        (["10.0.0.0/8"], lan_ask.COMMON_RISK),
        (["192.168.77.0/24", "172.20.10.0/28"], lan_ask.IPHONE_RISK),
        (["172.20.10.0/28", "10.0.0.0/24"], lan_ask.COMMON_RISK),
    ],
)
def test_the_risk_of_a_range(networks: list[str], risk: str) -> None:
    here = [Place("made up", "eth0", Network(IPv4Network(subnet), None)) for subnet in networks]
    assert lan_ask.range_risk(here) == risk


def test_the_mode_in_status(machine: Machine) -> None:
    machine.file.write_text('lan = "private"\n')  # as an older version wrote it
    status = lan_view.lan_status(machine.daemon().settings)
    assert status[0] == "LAN mode: every network (`muxtower expose lan --this-network` limits it)"
    assert machine.probes == []
    machine.file.write_text('lan = "approved"\n')
    assert lan_view.lan_status(machine.daemon().settings)[0] == "LAN mode: only networks you approved"
    approve(machine, HOME, RANGE)
    machine.scans = [Scan((home(None),))]
    status = lan_view.lan_status(machine.daemon().settings)
    assert f"Approved networks: {HOME}, 192.168.77.0/24 (any router)" in status and machine.probes == []
    assert f"Here: {PLACE} on eth0 (192.168.77.20): served" in status
    approve(machine, RANGE, mode="private")
    assert lan_view.lan_status(machine.daemon().settings)[0].startswith("LAN mode: every network")


def test_real_errors_stay_errors(machine: Machine, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    machine.scans = [Scan((tunnel(),))]
    assert machine.lan() == 1 and "No private network here" in capsys.readouterr().err
    assert not machine.file.exists()

    def broken() -> Scan:
        raise ScanError("ip timed out")

    monkeypatch.setattr(expose_lan, "scan", broken)
    assert machine.lan() == 1 and "Cannot read this machine's networks: ip timed out" in capsys.readouterr().err

    def unreadable(path: Path) -> LanConfig:
        raise ConfigUnreadable(f"{path} does not parse")

    monkeypatch.setattr(expose_lan, "read", unreadable)
    assert machine.lan() == 1 and "does not parse: fix it first" in capsys.readouterr().err


def test_two_interfaces_on_one_network_need_the_router_on_one(machine: Machine, capsys: Any) -> None:
    router = IPv4Address("192.168.77.1")
    wired = Interface("en1", True, (IPv4Interface("192.168.77.21/24"),), router, None, Unknown.INCOMPLETE)
    machine.scans = [Scan((wired, home()))]
    assert machine.lan() == 0
    assert [str(n) for n in read(machine.file).networks] == [HOME]
    assert said(capsys) == [f"LAN is on: {NAME} (also {ADDRESS}, http://192.168.77.21:8731)", NEXT]


def test_an_address_the_router_is_not_on_is_approved_by_its_range(machine: Machine, capsys: Any) -> None:
    both = (IPv4Interface("192.168.77.20/24"), IPv4Interface("10.20.30.40/24"))  # two addresses, one router
    machine.scans = [Scan((Interface("eth0", True, both, IPv4Address("192.168.77.1"), MAC),))]
    assert machine.lan() == 0
    assert said(capsys) == [
        f"LAN is on: {NAME} (also http://10.20.30.40:8731, {ADDRESS})",
        NO_ROUTER.replace(", so", " (10.20.30.0/24), so"),
        ROUTER_LATER,
        NEXT,
    ]
    assert [str(n) for n in read(machine.file).networks] == [HOME, "10.20.30.0/24 via any"]


def test_what_expose_writes_is_what_the_daemon_matches(machine: Machine) -> None:
    """A phone hotspot's router: not at .1, with a locally administered MAC address macOS prints short."""
    found = scan_darwin("? (192.168.77.168) at 7a:0:5e:0:53:a on en0 ifscope [ethernet]\n")
    machine.scans = [found]
    assert machine.lan() == 0
    assert "192.168.77.0/24 via 192.168.77.168 at 7a:00:5e:00:53:0a" in machine.config()
    assert list(plan(found, read(machine.file), {"127.0.0.1"}, set()).open) == ["192.168.77.21"]


def test_a_vpn_with_the_default_route_leaves_the_lan_approved(machine: Machine) -> None:
    """A Mac with a VPN on: the VPN's route first, the router's scoped to en0, its ARP entry scoped too."""
    routes = (
        "default            10.250.0.1         UGScg               utun9\n"
        "default            192.168.77.168     UGScIg                en0\n"
    )
    machine.scans = [
        scan_darwin("", routes),
        scan_darwin("? (192.168.77.168) at 7a:0:5e:0:53:a on en0 ifscope [ethernet]\n", routes),
    ]
    assert machine.lan() == 0
    assert "192.168.77.0/24 via 192.168.77.168 at 7a:00:5e:00:53:0a" in machine.config()


def test_expose_status_says_what_is_confirmed(machine: Machine) -> None:
    here = "Here: {} on eth0 (192.168.77.20): {}"

    def status(*networks: str) -> list[str]:
        machine.file.write_text(f'lan = "approved"\nlan_networks = [{", ".join(repr(n) for n in networks)}]\n')
        return lan_view.lan_status(machine.daemon().settings)

    machine.scans = [Scan((home(None, Unknown.NO_ENTRY),))]
    assert here.format(PLACE, "not approved") in status()
    assert here.format(PLACE, "served") in status(PLACE)
    unread = "served, router not confirmed (the system has no entry for the router)"
    lines = status(HOME)
    assert here.format(PLACE, unread) in lines and f"LAN: {ADDRESS} (not listening yet)" in lines
    machine.scans = [Scan((hidden(),))]
    assert here.format("192.168.77.0/24 via none", "served, router not confirmed") in status(HOME)
    machine.scans = [Scan((home(None),)), Scan((home(None),)), Scan((home(),))]
    assert here.format(HOME, "served") in status(HOME)


@pytest.mark.parametrize("mode", ['"private"', '"approved"', f'"approved"\nlan_networks = ["{HOME}"]'])
@pytest.mark.parametrize(
    ("held", "key"),
    [
        ('extra_hosts = ["192.168.77.20"]', "extra_hosts"),
        ('extra_hosts = ["0.0.0.0"]', "extra_hosts"),
        ('host = "192.168.77.20"', "host"),
    ],
)
def test_expose_status_says_a_fixed_listener_serves_the_address(
    machine: Machine, mode: str, held: str, key: str
) -> None:
    """In every mode, and whatever the router says: LAN mode adds no listener there."""
    machine.scans = [Scan((home(None, Unknown.NO_ENTRY),))]
    machine.file.write_text(f"{held}\nlan = {mode}\n")
    lines = lan_view.lan_status(machine.daemon().settings)
    assert (
        "Here: 192.168.77.0/24 via 192.168.77.1 on eth0 (192.168.77.20): "
        f"served by a fixed listener ({key}), not by LAN mode (after a restart, if you just added it)"
    ) in lines


def test_another_router_at_the_same_address_is_added_beside(machine: Machine) -> None:
    machine.lan()
    machine.scans = [Scan((home(mac="02:00:5e:00:53:99"),))]  # a café with the same factory-default subnet
    machine.lan()
    assert [str(n) for n in read(machine.file).networks] == [HOME, f"{PLACE} at 02:00:5e:00:53:99"]  # home stays


def test_a_network_without_a_router_is_approved_by_its_range(machine: Machine, capsys: Any) -> None:
    machine.scans = [Scan((cable(),))]
    assert machine.lan() == 0
    assert said(capsys) == [f"LAN is on: {NAME} (also http://10.9.0.2:8731)", NO_ROUTER, ROUTER_LATER, NEXT]
    assert '"10.9.0.0/24 via any"' in machine.config()
    machine.file.unlink()
    machine.scans = [Scan(())]
    assert machine.lan("--no-router-network", "10.9.0.0/24") == 0  # not here now
    assert said(capsys) == ["LAN is on. This machine is on no network you approved.", TRUSTED]
    assert modes(machine) == ("approved", ["10.9.0.0/24 via none"])
    machine.scans = [Scan((cable(),))]  # here now: what was asked for covers it
    assert machine.lan() == 0 and modes(machine) == ("approved", ["10.9.0.0/24 via none"])
    machine.file.unlink()
    assert machine.lan("--no-router-network", "10.9.0.0/24") == 0
    assert modes(machine) == ("approved", ["10.9.0.0/24 via none"])
    assert machine.lan("--no-router-network", "203.0.113.0/24") == 1


def test_a_router_a_vpn_hides(machine: Machine, capsys: Any) -> None:
    machine.scans = [Scan((hidden(),))]
    assert machine.lan() == 0 and said(capsys) == [ON, NO_ROUTER, ROUTER_LATER, NEXT]
    assert modes(machine) == ("approved", [RANGE])
    assert machine.lan("--this-network") == 0 and said(capsys) == [ON, NO_ROUTER, ROUTER_LATER, NEXT]
    assert modes(machine) == ("approved", [RANGE])  # still hidden
    machine.scans = [Scan((home(),))]  # the VPN is off: served as it was, whatever the router
    assert machine.lan() == 0 and said(capsys) == [RANGE_ON, f"{PLAIN} Next: muxtower pair", BACK]
    assert modes(machine) == ("approved", [RANGE])
    for seen, entry in ((home(None), PLACE), (home(), HOME)):  # limited to it: what is known now replaces it
        machine.scans = [Scan((seen,))]
        assert machine.lan("--this-network") == 0
        assert modes(machine) == ("approved", [entry])
    machine.scans = [Scan((hidden(),))]  # on again: approved already, by its router
    said(capsys)
    assert machine.lan() == 0 and said(capsys) == [ON, NEXT]
    assert [str(n) for n in read(machine.file).networks] == [HOME]
    machine.lan("--forget")
    assert "lan_networks" not in machine.config()


def test_forget_off_and_name(machine: Machine, capsys: Any) -> None:
    machine.file.write_text('extra_hosts = ["fd00::1"]\n')
    machine.lan("--name", "Box.Example")
    assert 'lan_name = "box.example"' in machine.config()
    assert machine.lan("--name", "not a name!") == 1
    machine.lan("--forget")
    assert "lan_networks" not in machine.config() and 'lan = "approved"' in machine.config()
    assert machine.lan("--off") == 0
    assert machine.config() == ""
    assert "Restart muxtower to close the fixed listeners." in capsys.readouterr().out


def test_fixed_listeners_move_over_only_where_lan_mode_serves_them(machine: Machine, capsys: Any) -> None:
    machine.scans = [Scan((home(), tunnel()))]
    hosts = '["192.168.77.20", "10.66.0.2", "10.1.1.1", "fd00::1", "0.0.0.0"]'
    machine.file.write_text(f"extra_hosts = {hosts}\n")
    assert machine.lan() == 0
    out = capsys.readouterr().out
    assert "Restart muxtower: its old listener on every network (0.0.0.0) is open until then." in out
    assert 'extra_hosts = ["10.66.0.2", "10.1.1.1", "fd00::1"]' in machine.config()


def test_any_private_keeps_a_wildcard_and_says_so(machine: Machine, capsys: Any) -> None:
    machine.file.write_text('extra_hosts = ["0.0.0.0"]\n')
    machine.lan("--any-private")
    assert "still listens on every IPv4 interface" in capsys.readouterr().out
    assert 'extra_hosts = ["0.0.0.0"]' in machine.config()


def test_approved_mode_refused_while_host_listens_everywhere(machine: Machine) -> None:
    assert machine.lan(host="0.0.0.0") == 1  # noqa: S104
    assert not machine.file.exists()


def test_a_symlinked_config_is_replaced_where_it_points(machine: Machine) -> None:
    real = machine.tmp / "dotfiles" / "config.toml"
    real.parent.mkdir()
    real.write_text("port = 8731\n")
    os.symlink(real, machine.file)
    machine.lan()
    assert machine.file.is_symlink() and HOME in real.read_text()


# --- pair ----------------------------------------------------------------------------------------------------


def pair_out(machine: Machine, capsys: Any, monkeypatch: pytest.MonkeyPatch, lan: bool = False, **o: Any) -> str:
    monkeypatch.setattr(LocalDaemon, "ensure_running", lambda _: None)
    monkeypatch.setattr(LocalDaemon, "request", lambda *_: {"code": "example", "expires_at": "2030-01-01T12:00:00Z"})
    monkeypatch.setattr(pair, "tailscale_url", lambda port: None)
    monkeypatch.setattr(pair, "_lan_ip", lambda: None)
    capsys.readouterr()
    args = argparse.Namespace(url=None, app=None, lan=lan, revoke=None, join=None, leave=False, code=None)
    assert pair.cmd_pair(args, machine.daemon(**o)) == 0
    return str(capsys.readouterr().out)


def test_pair_shows_the_local_name_qr(machine: Machine, capsys: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    machine.lan()
    out = pair_out(machine, capsys, monkeypatch)
    assert "open http://build-box.local:8731/pair#u=http%3A%2F%2Fbuild-box.local%3A8731&c=example" in out
    assert "Doesn't open on the device? http://192.168.77.20:8731" in out and "Plain HTTP" in out
    machine.name = None
    out = pair_out(machine, capsys, monkeypatch)
    assert "open http://192.168.77.20:8731/pair#" in out and "No .local name found" in out


def test_pair_with_public_url_offers_the_lan_qr(machine: Machine, capsys: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    machine.lan()
    out = pair_out(machine, capsys, monkeypatch, public_url="https://box.example")
    assert "open https://box.example/pair#" in out
    assert "LAN (plain HTTP): http://build-box.local:8731; `muxtower pair --lan` shows its QR code" in out
    out = pair_out(machine, capsys, monkeypatch, lan=True, public_url="https://box.example")
    assert "open http://build-box.local:8731/pair#" in out


def test_pair_on_an_unapproved_network(machine: Machine, capsys: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    machine.lan()
    machine.scans = [Scan((office(),))]
    out = pair_out(machine, capsys, monkeypatch)
    assert "LAN is off here: 10.20.30.0/24 via 10.20.30.1 is not approved. `muxtower expose lan` approves it." in out
    assert "/pair#" not in out


def test_pair_offers_an_approved_network_whose_router_is_not_confirmed(
    machine: Machine, capsys: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine.lan()
    machine.scans = [Scan((home(None, Unknown.NO_ENTRY),))]
    assert f"open {NAME}/pair#" in pair_out(machine, capsys, monkeypatch)
