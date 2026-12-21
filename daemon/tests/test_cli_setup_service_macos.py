"""`muxtower setup`'s background service on macOS: a launchd agent, every launchctl call faked, and starting the
installed service instead of an unmanaged daemon (`muxtower run`, `pair`); the allow-list of service commands."""

import plistlib
import stat
import subprocess
from pathlib import Path

import pytest

from muxtower.cli import client
from muxtower.cli.client import LocalDaemon
from muxtower.cli.setup import service
from muxtower.cli.setup.managed import brew_plist, plist_path, start_installed, unit_path
from muxtower.cli.setup.steps import run_step
from muxtower.cli.setup.system import Ran, allowed
from muxtower.cli.setup.units import plist, unit
from muxtower.config import load_settings
from tests.setup_fakes import UID, USER, FakeSystem, Machine, no_subprocess  # noqa: F401

pytestmark = pytest.mark.usefixtures("no_subprocess")

JOB = f"gui/{UID}/dev.muxtower.daemon"


def mac(tmp_path: Path, answers: list[str] | None = None, loaded: bool = False, pid: bool = False) -> Machine:
    machine = Machine(tmp_path, "darwin", answers)
    shown = "state = running\n\tpid = 4242\n" if pid else "state = not running\n"
    machine.system.answers = {f"launchctl print {JOB}": Ran(0, shown) if loaded else Ran(113, "", "not found")}
    machine.system.effects["launchctl bootstrap"] = lambda: setattr(machine.daemon, "up", True)
    return machine


def test_the_plist_runs_this_install_and_lets_the_tmux_server_live() -> None:
    data = plistlib.loads(plist("/opt/homebrew/opt/muxtower/libexec/bin/python", {"PATH": "/opt/homebrew/bin:/usr/bin"},
                                "/Users/ada/.local/state/muxtower/daemon.log"))  # fmt: skip
    assert data["Label"] == "dev.muxtower.daemon"
    assert data["ProgramArguments"] == ["/opt/homebrew/opt/muxtower/libexec/bin/python", "-m", "muxtower", "serve"]
    assert data["EnvironmentVariables"] == {"PATH": "/opt/homebrew/bin:/usr/bin"}
    assert data["KeepAlive"] == {"SuccessfulExit": False} and data["RunAtLoad"] is True
    assert data["AbandonProcessGroup"] is True and data["ThrottleInterval"] == 10
    assert data["StandardErrorPath"] == data["StandardOutPath"] == "/Users/ada/.local/state/muxtower/daemon.log"


def test_install_loads_the_agent_when_no_daemon_runs(tmp_path: Path) -> None:
    machine = mac(tmp_path, answers=[""])
    run_step(machine.context(), service.SERVICE)
    path = plist_path(machine.home)
    assert plistlib.loads(path.read_bytes())["ProgramArguments"][0] == machine.python
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert ["launchctl", "bootstrap", f"gui/{UID}", str(path)] in machine.system.calls
    assert "Started" in machine.text()


def test_install_does_not_load_the_agent_while_another_daemon_holds_the_port(tmp_path: Path) -> None:
    machine = mac(tmp_path, answers=[""])
    machine.daemon.up = True
    run_step(machine.context(), service.SERVICE)
    assert plist_path(machine.home).exists()
    assert not machine.system.ran("launchctl", "bootstrap") and "holds the port" in machine.text()


def test_brew_services_is_left_to_brew(tmp_path: Path) -> None:
    machine = mac(tmp_path)
    brew_plist(machine.home).parent.mkdir(parents=True)
    brew_plist(machine.home).write_bytes(plistlib.dumps({"Label": "homebrew.mxcl.muxtower"}))
    ctx = machine.context()
    assert [o.key for o in service.options(ctx)] == ["keep"] and "brew services" in service.current(ctx)


@pytest.mark.parametrize("stop", [False, True])
def test_remove_unloads_a_running_agent_only_when_told_to(tmp_path: Path, stop: bool) -> None:
    machine = mac(tmp_path, answers=["3", "y" if stop else ""], loaded=True, pid=True)
    path = plist_path(machine.home)
    path.parent.mkdir(parents=True)
    path.write_bytes(plist(machine.python, {"PATH": "/usr/bin"}, "/tmp/daemon.log"))  # noqa: S108
    assert service.current(machine.context()) == "installed (launchd), running"
    run_step(machine.context(), service.SERVICE)
    assert not path.exists()
    assert machine.system.ran("launchctl", "bootout") is stop


def test_start_installed_starts_only_setups_own_service(tmp_path: Path) -> None:
    home = tmp_path / "ada"
    system = FakeSystem({"systemctl --user is-enabled": Ran(0, "enabled\n")})
    assert start_installed(system, "linux", {}, home) is None and system.calls == []
    unit_path({}, home).parent.mkdir(parents=True)
    unit_path({}, home).write_text("[Service]\nExecStart=/usr/bin/muxtower serve\n")  # the owner's own
    assert start_installed(system, "linux", {}, home) is None and system.calls == []
    unit_path({}, home).write_text(unit("/usr/bin/python3", {"PATH": "/usr/bin"}))
    assert start_installed(system, "linux", {}, home) == "systemd"
    assert system.calls[-1] == ["systemctl", "--user", "start", "muxtower.service"]
    system.answers["systemctl --user is-enabled"] = Ran(1, "disabled\n")  # installed, not enabled: not ours to start
    assert start_installed(system, "linux", {}, home) is None

    plist_path(home).parent.mkdir(parents=True)
    plist_path(home).write_bytes(plist("/usr/bin/python3", {"PATH": "/usr/bin"}, "/tmp/d.log"))  # noqa: S108
    mac_system = FakeSystem({f"launchctl print {JOB}": Ran(113)})
    assert start_installed(mac_system, "darwin", {}, home) == "launchd"
    assert mac_system.calls[-1] == ["launchctl", "bootstrap", f"gui/{UID}", str(plist_path(home))]
    mac_system.answers = {}
    assert start_installed(mac_system, "darwin", {}, home) == "launchd"
    assert mac_system.calls[-1] == ["launchctl", "kickstart", JOB]


def test_ensure_running_starts_the_installed_service_not_a_second_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    daemon = LocalDaemon(load_settings(env={}, overrides={"state_dir": tmp_path, "port": 8731}))
    answers = iter([False, True])
    monkeypatch.setattr(daemon, "running", lambda: next(answers))
    monkeypatch.setattr(client, "start_installed_service", lambda: "systemd")
    monkeypatch.setattr(client.time, "sleep", lambda _: None)
    started: list[object] = []
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: started.append(a))
    daemon.ensure_running(inside=False)
    assert started == []


@pytest.mark.parametrize(
    ("argv", "ok"),
    [
        (["systemctl", "--user", "show-environment"], True),
        (["systemctl", "--user", "daemon-reload"], True),
        (["systemctl", "--user", "start", "muxtower.service"], True),
        (["systemctl", "--user", "show", "muxtower.service", "--property=ActiveState", "--value"], True),
        (["systemctl", "--user", "start", "other.service"], False),
        (["systemctl", "start", "muxtower.service"], False),
        (["systemctl", "--user", "restart", "muxtower.service"], False),
        (["systemctl", "--user", "daemon-reload", "now"], False),
        (["loginctl", "show-user", USER, "--property=Linger", "--value"], True),
        (["loginctl", "show-user", "root", "--property=Linger", "--value"], False),
        (["loginctl", "--no-ask-password", "enable-linger"], True),
        (["loginctl", "enable-linger", "root"], False),
        (["launchctl", "print", JOB], True),
        (["launchctl", "kickstart", JOB], True),
        (["launchctl", "bootstrap", f"gui/{UID}", "/Users/ada/Library/LaunchAgents/dev.muxtower.daemon.plist"], True),
        (["launchctl", "bootstrap", f"gui/{UID}", "/Users/ada/Library/LaunchAgents/other.plist"], False),
        (["launchctl", "bootout", "gui/0/dev.muxtower.daemon"], False),
        (["launchctl", "enable", JOB], False),
        (["sudo", "loginctl", "enable-linger", USER], False),
        (["sh", "-c", "systemctl --user start muxtower.service"], False),
        ([], False),
    ],
)
def test_the_real_system_runs_only_the_listed_commands(argv: list[str], ok: bool) -> None:
    assert allowed(argv, USER, UID) is ok
