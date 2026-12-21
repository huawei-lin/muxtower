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
from muxtower.lan.scan import Interface, Scan

MAC = "02:00:5e:00:53:01"
HOME = f"192.168.77.0/24 via 192.168.77.1 at {MAC}"
OFFICE = "10.20.30.0/24 via 10.20.30.1 at 02:00:5e:00:53:02"


def home(mac: str | None = MAC) -> Interface:
    return Interface("eth0", True, (IPv4Interface("192.168.77.20/24"),), IPv4Address("192.168.77.1"), mac)


def office() -> Interface:
    return Interface("wlan0", True, (IPv4Interface("10.20.30.40/24"),), IPv4Address("10.20.30.1"), "02:00:5e:00:53:02")


def cable() -> Interface:
    return Interface("eth1", True, (IPv4Interface("10.9.0.2/24"),), None, None)


def tunnel() -> Interface:
    return Interface("wg0", False, (IPv4Interface("10.66.0.2/32"),), None, None)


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
        monkeypatch.setattr(expose_lan, "probe_router", lambda gw, src: self.probes.append((str(gw), str(src))))
        monkeypatch.setattr(expose_lan.time, "sleep", lambda _: None)
        monkeypatch.setattr(lan_view, "_listening", lambda address, port: False)
        monkeypatch.setattr(LocalDaemon, "running", lambda _: True)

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


def test_an_unknown_router_is_probed_then_approved_or_not(machine: Machine, capsys: Any) -> None:
    machine.scans = [Scan((home(mac=None),)), Scan((home(mac=None),)), Scan((home(),))]
    assert machine.lan() == 0
    assert machine.probes == [("192.168.77.1", "192.168.77.20")] and HOME in machine.config()
    machine.file.unlink()
    machine.scans = [Scan((home(mac=None),))]
    assert machine.lan() == 0
    out = capsys.readouterr().out
    assert "Router not identified on 192.168.77.0/24 via 192.168.77.1: not approved" in out
    assert "lan_networks" not in machine.config()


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
    assert "10.66.0.2 kept as a fixed listener: on wg0" in out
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
