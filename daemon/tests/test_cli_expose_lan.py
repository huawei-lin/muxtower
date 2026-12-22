"""`muxtower expose lan` (LAN mode) and `muxtower pair` with it, on made-up networks: build-box on 192.168.77.0/24
at home, 10.20.30.0/24 at the office, a cable on 10.9.0.0/24, a WireGuard tunnel."""

import argparse
import os
import stat
from ipaddress import IPv4Address, IPv4Interface
from pathlib import Path
from typing import Any

import pytest

from muxtower.cli import expose_lan, lan_view, pair
from muxtower.cli.client import LocalDaemon
from muxtower.config import load_settings
from muxtower.lan.config import read
from muxtower.lan.identify import Ports
from muxtower.lan.networks import Network
from muxtower.lan.plan import plan
from muxtower.lan.router import Sent, Unknown, next_step
from muxtower.lan.scan import Interface, Scan, scan

MAC = "02:00:5e:00:53:01"
HOME = f"192.168.77.0/24 via 192.168.77.1 at {MAC}"
OFFICE = "10.20.30.0/24 via 10.20.30.1 at 02:00:5e:00:53:02"


def home(mac: str | None = MAC, why: Unknown | None = None) -> Interface:
    return Interface("eth0", True, (IPv4Interface("192.168.77.20/24"),), IPv4Address("192.168.77.1"), mac, why)


def office() -> Interface:
    return Interface("wlan0", True, (IPv4Interface("10.20.30.40/24"),), IPv4Address("10.20.30.1"), "02:00:5e:00:53:02")


def cable() -> Interface:
    return Interface("eth1", True, (IPv4Interface("10.9.0.2/24"),), None, None)


def tunnel() -> Interface:
    return Interface("wg0", False, (IPv4Interface("10.66.0.2/32"),), None, None)


def scan_darwin(arp: str) -> Scan:
    answers = {
        "/sbin/ifconfig": "en0: flags=8863<UP> mtu 1500\n\tether 02:00:5e:00:53:20\n"
        "\tinet 192.168.77.21 netmask 0xffffff00 broadcast 192.168.77.255\n",
        "/usr/sbin/netstat": "default            192.168.77.168     UGScg                 en0\n",
        "/usr/sbin/arp": arp,
    }
    return scan("darwin", run=lambda argv: answers[argv[0]])


class Machine:
    def __init__(self, tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp = tmp
        self.file = tmp / "config.toml"
        self.scans: list[Scan] = [Scan((home(),))]
        self.probes: list[tuple[str, str]] = []
        self.name: str | None = "build-box.local"
        for module in (expose_lan, lan_view):
            monkeypatch.setattr(module, "scan", self.scan)
            monkeypatch.setattr(module, "local_name", lambda: self.name)
        self.now = 0.0
        self.sent = Sent.SENT  # what the system says of a probe
        monkeypatch.setattr(
            lan_view, "router_ports", lambda: Ports(self.scan, self.probe, self.sleep, lambda: self.now)
        )
        monkeypatch.setattr(lan_view, "_listening", lambda address, port: False)
        monkeypatch.setattr(LocalDaemon, "running", lambda _: True)

    def probe(self, gateway: IPv4Address, source: IPv4Address) -> Sent:
        self.probes.append((str(gateway), str(source)))
        return self.sent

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
        given = list(answers)
        args = argparse.Namespace(
            via="lan", ip=None, all=False, off="--off" in flags, approved="--approved" in flags,
            any_private="--any-private" in flags, forget="--forget" in flags, name=None, no_router_network=[],
        )  # fmt: skip
        if "--name" in flags:
            args.name = flags[flags.index("--name") + 1]
        if "--no-router-network" in flags:
            args.no_router_network = [flags[flags.index("--no-router-network") + 1]]
        return expose_lan.cmd_lan(args, self.daemon(**overrides), interactive=tty, ask=lambda _: given.pop(0))

    def config(self) -> str:
        return self.file.read_text()


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Machine:
    return Machine(tmp_path, monkeypatch)


def test_first_run_asks_and_approves_this_network(machine: Machine, capsys: pytest.CaptureFixture[str]) -> None:
    machine.file.write_text("# mine\nport = 8731\n[listen]\n")
    machine.file.chmod(0o640)
    assert machine.lan(tty=True, answers=("",)) == 0
    out = capsys.readouterr().out
    assert "1. Only networks I approve (recommended). Approved now: 192.168.77.0/24 via 192.168.77.1" in out
    assert f"Approved {HOME}" in out
    assert "LAN: http://build-box.local:8731  (now also http://192.168.77.20:8731)" in out
    assert "picks this up within 5 s" in out and "Next: muxtower pair" in out
    assert 'lan = "approved"\n' in machine.config() and f'lan_networks = ["{HOME}"]' in machine.config()
    assert "# mine\nport = 8731\n[listen]" in machine.config()
    assert stat.S_IMODE(machine.file.stat().st_mode) == 0o640
    assert not [p for p in machine.tmp.iterdir() if p.name.startswith(".config.toml.")]  # no temp file left


def test_any_private_and_the_non_tty_default(machine: Machine) -> None:
    assert machine.lan(tty=True, answers=("2",)) == 0
    assert 'lan = "private"' in machine.config() and "lan_networks" not in machine.config()
    machine.file.unlink()
    assert machine.lan() == 0  # no terminal, no flag: approved, this network
    assert 'lan = "approved"' in machine.config() and HOME in machine.config()


def test_a_new_network_is_approved_on_rerun_without_asking(machine: Machine, capsys: Any) -> None:
    machine.lan()
    machine.scans = [Scan((office(),))]
    assert machine.lan(tty=True) == 0  # no answers to give: it must not ask
    assert f"Approved {OFFICE}" in capsys.readouterr().out
    assert HOME in machine.config() and OFFICE in machine.config()
    machine.lan()
    assert f"Already approved: {OFFICE}" in capsys.readouterr().out


def test_an_unknown_router_is_asked_for_then_approved_and_served(machine: Machine, capsys: Any) -> None:
    machine.file.write_text('extra_hosts = ["192.168.77.20"]\n')
    machine.scans = [Scan((home(None, Unknown.NO_ENTRY),)), Scan((home(None, Unknown.INCOMPLETE),)), Scan((home(),))]
    assert machine.lan() == 0
    assert machine.probes == [("192.168.77.1", "192.168.77.20")] and HOME in machine.config()
    out = capsys.readouterr().out  # what is said comes from the scan that found it, not the one before
    assert f"Approved {HOME}" in out and "192.168.77.20 is no fixed listener any more" in out
    assert "LAN: http://build-box.local:8731" in out and "Next: muxtower pair" in out
    assert "extra_hosts" not in machine.config()


def test_a_router_that_never_answers_says_why_and_what_to_do(machine: Machine, capsys: Any) -> None:
    machine.file.write_text('extra_hosts = ["192.168.77.20"]\n')
    machine.scans = [Scan((home(None, Unknown.INCOMPLETE),))]
    assert machine.lan() == 1
    out = capsys.readouterr().out
    assert (
        "192.168.77.0/24 via 192.168.77.1: not approved, couldn't read the router's hardware address: "
        "the router did not answer. Check that `ping 192.168.77.1` gets an answer, or that this machine "
        "reaches the internet, then run `muxtower expose lan`."
    ) in out
    assert "192.168.77.20 kept as a fixed listener, served as before: its network is not approved." in out
    assert "Still served as before by a fixed listener: http://192.168.77.20:8731" in out
    assert "nothing to serve on" not in out and "in a moment" not in out and "muxtower pair" not in out
    assert "lan_networks" not in machine.config() and "192.168.77.20" in machine.config()


def test_with_no_listener_at_all_a_failure_says_nothing_is_served(machine: Machine, capsys: Any) -> None:
    machine.scans = [Scan((home(None, Unknown.TIMEOUT),))]
    assert machine.lan() == 1
    out = capsys.readouterr().out
    assert "lookup timed out" in out and "nothing to serve on this network now" in out
    assert "muxtower pair" not in out and "Plain HTTP" not in out


def test_two_interfaces_on_one_network_need_the_router_on_one(machine: Machine, capsys: Any) -> None:
    router = IPv4Address("192.168.77.1")
    wired = Interface("en1", True, (IPv4Interface("192.168.77.21/24"),), router, None, Unknown.INCOMPLETE)
    machine.scans = [Scan((wired, home()))]
    assert machine.lan() == 0
    out = capsys.readouterr().out
    assert f"Approved {HOME}" in out and "not approved" not in out


def test_a_router_outside_the_network_is_not_said_to_be_approved(machine: Machine, capsys: Any) -> None:
    both = (IPv4Interface("192.168.77.20/24"), IPv4Interface("10.20.30.40/24"))  # two addresses, one router
    machine.scans = [Scan((Interface("eth0", True, both, IPv4Address("192.168.77.1"), MAC),))]
    assert machine.lan() == 0
    out = capsys.readouterr().out
    assert f"Approved {HOME}" in out
    assert "10.20.30.0/24 via 192.168.77.1: not approved, its router is outside that private network." in out
    assert read(machine.file).networks == (Network(both[0].network, IPv4Address("192.168.77.1"), MAC),)


def test_what_expose_writes_is_what_the_daemon_matches(machine: Machine) -> None:
    """A phone hotspot's router: not at .1, with a locally administered MAC address macOS prints short."""
    found = scan_darwin("? (192.168.77.168) at 7a:0:5e:0:53:a on en0 ifscope [ethernet]\n")
    machine.scans = [found]
    assert machine.lan() == 0
    assert "192.168.77.0/24 via 192.168.77.168 at 7a:00:5e:00:53:0a" in machine.config()
    assert list(plan(found, read(machine.file), {"127.0.0.1"}, set()).open) == ["192.168.77.21"]


def test_expose_status_says_why_and_asks_an_idle_approved_router(machine: Machine, capsys: Any) -> None:
    machine.scans = [Scan((home(None, Unknown.REFUSED),))]
    machine.file.write_text('lan = "approved"\n')
    machine.sent = Sent.REFUSED
    lines = lan_view.lan_status(machine.daemon().settings)
    assert "Asking the router for its hardware address…" in capsys.readouterr().err
    assert (
        "Here: 192.168.77.0/24 via 192.168.77.1 on eth0 (192.168.77.20): not approved "
        "(couldn't read the router's hardware address: the system refused to send to the router). "
        + next_step(Unknown.REFUSED, "192.168.77.1")
    ) in lines
    machine.file.write_text(f'lan = "approved"\nlan_networks = ["{HOME}"]\n')
    machine.scans = [Scan((home(None, Unknown.NO_ENTRY),)), Scan((home(),))]
    assert any(line.endswith("(192.168.77.20): served") for line in lan_view.lan_status(machine.daemon().settings))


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


def test_another_router_at_the_same_address_is_added_beside(machine: Machine, capsys: Any) -> None:
    machine.lan()
    machine.scans = [Scan((home(mac="02:00:5e:00:53:99"),))]  # a café with the same factory-default subnet
    machine.lan()
    assert f"(another router at the same address as {HOME})" in capsys.readouterr().out
    assert MAC in machine.config() and "02:00:5e:00:53:99" in machine.config()  # home stays approved


def test_a_network_without_a_router_is_approved_only_explicitly(machine: Machine, capsys: Any) -> None:
    machine.scans = [Scan((cable(),))]
    assert machine.lan() == 0
    assert "10.9.0.0/24 has no router" in capsys.readouterr().out and "lan_networks" not in machine.config()
    assert machine.lan(tty=True, answers=("", "")) == 0  # mode asked (approved), then N
    assert "lan_networks" not in machine.config()
    machine.file.unlink()
    assert machine.lan(tty=True, answers=("", "y")) == 0
    assert '"10.9.0.0/24 via none"' in machine.config()
    machine.file.unlink()
    assert machine.lan("--no-router-network", "10.9.0.0/24") == 0
    assert '"10.9.0.0/24 via none"' in machine.config()
    assert machine.lan("--no-router-network", "203.0.113.0/24") == 1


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
    assert "192.168.77.20 is no fixed listener any more" in out
    assert "10.66.0.2 kept as a fixed listener, served as before: on wg0" in out
    assert "10.1.1.1 kept as a fixed listener: not on this machine now" in out
    assert "fd00::1 kept as a fixed listener: IPv6 stays a fixed listener" in out
    assert "Removed the 0.0.0.0 listener" in out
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


def test_pair_says_why_an_approved_network_is_off(machine: Machine, capsys: Any, monkeypatch: Any) -> None:
    machine.lan()
    machine.scans = [Scan((home(None, Unknown.NO_ENTRY),))]
    machine.sent = Sent.DOWN
    out = pair_out(machine, capsys, monkeypatch)
    assert "the router stopped answering. Wait 20 s, then run `muxtower expose lan`." in out
    assert "LAN is off here, on 192.168.77.0/24 via 192.168.77.1: couldn't read the router's hardware address" in out
