"""`muxtower setup`'s background service on Linux: a systemd user unit and linger, every call to systemctl and loginctl
faked (`FakeSystem`), on a made-up machine (ada on build-box)."""

import stat
from pathlib import Path

import pytest

from muxtower.cli.setup import service
from muxtower.cli.setup.managed import unit_path
from muxtower.cli.setup.steps import Option, run_step
from muxtower.cli.setup.system import Ran
from muxtower.cli.setup.units import MARK, carried, unit
from tests.setup_fakes import Machine, no_subprocess  # noqa: F401

pytestmark = pytest.mark.usefixtures("no_subprocess")

PYTHON = "/home/ada/.local/share/pipx/venvs/muxtower/bin/python"

GOLDEN = f"""{MARK}
[Unit]
Description=muxtower
StartLimitIntervalSec=120
StartLimitBurst=5

[Service]
Type=simple
ExecStart="{PYTHON}" "-m" "muxtower" "serve"
Environment="PATH=/home/ada/.local/bin:/usr/bin:/bin"
Environment="MUXTOWER_CONFIG=/home/ada/dotfiles/muxtower.toml"
Restart=on-failure
RestartSec=5
# Stopping or restarting muxtower ends muxtower only, not the tmux server your agents run in.
KillMode=process

[Install]
WantedBy=default.target
"""


def linux(tmp_path: Path, answers: list[str] | None = None, enabled: bool = False, active: bool = False,
          linger: str = "no", user_manager: bool = True) -> Machine:  # fmt: skip
    machine = Machine(tmp_path, "linux", answers)
    machine.system.answers = {
        "systemctl --user show-environment": Ran(0 if user_manager else 1),
        "systemctl --user is-enabled": Ran(0, "enabled\n") if enabled else Ran(1, "disabled\n"),
        "systemctl --user is-active": Ran(0, "active\n") if active else Ran(3, "inactive\n"),
        "loginctl show-user": Ran(0, f"{linger}\n"),
    }
    machine.system.effects["systemctl --user start"] = lambda: setattr(machine.daemon, "up", True)
    return machine


def test_the_unit_runs_this_installs_python_with_the_carried_variables_only() -> None:
    env = {"PATH": "/home/ada/.local/bin:/usr/bin:/bin", "MUXTOWER_CONFIG": "/home/ada/dotfiles/muxtower.toml"}
    assert unit(PYTHON, env) == GOLDEN


def test_a_unit_value_is_quoted_and_escaped_for_systemd() -> None:
    text = unit('/opt/my tools/50%/"x"/$HOME/python', {"PATH": "/usr/bin"})
    assert 'ExecStart="/opt/my tools/50%%/\\"x\\"/$$HOME/python" "-m" "muxtower" "serve"' in text
    with pytest.raises(ValueError, match="line break"):
        unit("/opt/py\nthon", {"PATH": "/usr/bin"})


def test_carried_keeps_path_folders_that_exist_and_location_variables_never_a_key() -> None:
    env = {
        "PATH": "/home/ada/.local/bin:/home/ada/proj/.venv/bin:/gone:relative:/usr/bin:/home/ada/.local/bin",
        "VIRTUAL_ENV": "/home/ada/proj/.venv",
        "MUXTOWER_STATE_DIR": "/home/ada/state",
        "XDG_CONFIG_HOME": "/home/ada/cfg",
        "MUXTOWER_ASR_API_KEY": "made-up-key-123",
        "MUXTOWER_PUBLIC_URL": "https://muxtower.example.com",
    }
    found = carried(env, exists=lambda p: p != "/gone")
    assert found.env == {
        "PATH": "/home/ada/.local/bin:/usr/bin",
        "MUXTOWER_STATE_DIR": "/home/ada/state",
        "XDG_CONFIG_HOME": "/home/ada/cfg",
    }
    assert any("virtualenv" in d for d in found.dropped) and any("/gone" in d for d in found.dropped)
    assert "made-up-key-123" not in unit(PYTHON, found.env)


def test_install_writes_enables_starts_and_turns_linger_on(tmp_path: Path) -> None:
    machine = linux(tmp_path, answers=["", ""])  # Install, linger yes
    run_step(machine.context(), service.SERVICE)
    path = unit_path(machine.env, machine.home)
    assert path.read_text().startswith(MARK) and f'"{machine.python}" "-m" "muxtower" "serve"' in path.read_text()
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    reads = ("show-environment", "is-enabled", "is-active", "ada")
    changing = [c for c in machine.system.calls if c[2] not in reads]
    assert changing == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "muxtower.service"],
        ["systemctl", "--user", "start", "muxtower.service"],
        ["loginctl", "--no-ask-password", "enable-linger"],
    ]
    assert "Started" in machine.text() and "Linger on" in machine.text()
    assert "Carries: PATH" in machine.text()


def test_linger_refused_says_the_sudo_command_and_never_runs_sudo(tmp_path: Path) -> None:
    machine = linux(tmp_path, answers=["", ""])
    machine.system.answers["loginctl --no-ask-password"] = Ran(1, "", "Access denied")
    outcome = run_step(machine.context(), service.SERVICE)
    assert outcome.ok and "sudo loginctl enable-linger ada" in machine.text()
    assert all("sudo" not in call for call in machine.system.calls)


def test_a_daemon_not_run_by_the_service_keeps_the_port_and_the_service_is_not_started(tmp_path: Path) -> None:
    machine = linux(tmp_path, answers=["", "n"], linger="no")
    machine.daemon.up = True
    run_step(machine.context(), service.SERVICE)
    assert machine.system.ran("systemctl", "--user", "enable")
    assert not machine.system.ran("systemctl", "--user", "start")
    assert "holds the port" in machine.text()
    machine.system.answers["systemctl --user is-enabled"] = Ran(0, "enabled\n")
    assert service.current(machine.context()).startswith(
        "installed (systemd), not running; a daemon not run by the service holds the port"
    )


def test_a_running_service_is_never_restarted_and_an_unchanged_unit_not_rewritten(tmp_path: Path) -> None:
    machine = linux(tmp_path, answers=["2"], enabled=True, active=True, linger="yes")
    path = unit_path(machine.env, machine.home)
    path.parent.mkdir(parents=True)
    path.write_text(unit(machine.python, carried(machine.env).env))
    run_step(machine.context(), service.SERVICE)  # Update
    assert "is up to date" in machine.text()
    assert not machine.system.ran("systemctl", "--user", "daemon-reload")
    assert not any(c[2] in ("start", "stop", "restart") for c in machine.system.calls if c[0] == "systemctl")
    machine.env["PATH"] = "/usr/bin"  # a new PATH: rewritten, reloaded, and the restart left to the owner
    machine.answers = ["2"]
    run_step(machine.context(), service.SERVICE)
    assert machine.system.ran("systemctl", "--user", "daemon-reload")
    assert not any(c[2] in ("start", "stop", "restart") for c in machine.system.calls if c[0] == "systemctl")
    assert "systemctl --user restart muxtower` when convenient" in machine.text()


def test_a_unit_setup_did_not_write_is_never_changed_or_removed(tmp_path: Path) -> None:
    machine = linux(tmp_path)
    path = unit_path(machine.env, machine.home)
    path.parent.mkdir(parents=True)
    path.write_text("[Service]\nExecStart=/home/ada/.local/bin/muxtower serve\n")
    ctx = machine.context()
    assert [o.key for o in service.options(ctx)] == ["keep"]
    assert "left alone" in service.current(ctx)
    for key in ("install", "remove"):
        assert not service.apply(ctx, Option(key, key)).ok
    assert path.read_text().startswith("[Service]")


@pytest.mark.parametrize("stop", [False, True])
def test_remove_asks_before_stopping_the_daemon(tmp_path: Path, stop: bool) -> None:
    machine = linux(tmp_path, answers=["3", "y" if stop else ""], enabled=True, active=True, linger="yes")
    path = unit_path(machine.env, machine.home)
    path.parent.mkdir(parents=True)
    path.write_text(unit(machine.python, {"PATH": "/usr/bin"}))
    run_step(machine.context(), service.SERVICE)
    assert not path.exists()
    assert machine.system.ran("systemctl", "--user", "stop") is stop
    assert machine.system.ran("systemctl", "--user", "disable", "muxtower.service")
    assert "loginctl disable-linger ada" in machine.text()


def test_without_a_user_manager_only_not_now_and_the_unit_to_write_by_hand(tmp_path: Path) -> None:
    machine = linux(tmp_path, user_manager=False)
    ctx = machine.context()
    assert "no systemd user manager" in service.current(ctx)
    assert [o.key for o in service.options(ctx)] == ["later"]
    outcome = service.apply(ctx, Option("install", "Install it"))
    assert not outcome.ok and MARK in outcome.lines
    assert {c[2] for c in machine.system.calls} == {"show-environment"}


@pytest.mark.parametrize(
    ("where", "said"),
    [
        ("checkout", "source checkout"),
        ("uvx", "for this run only"),
        ("pipx-run", "for this run only"),
        ("claude", "inside Claude Code"),
    ],
)
def test_setup_refuses_a_service_for_an_install_that_will_not_last(tmp_path: Path, where: str, said: str) -> None:
    machine = linux(tmp_path)
    if where == "checkout":
        machine.module_file = str(machine.home / "code" / "muxtower" / "daemon" / "src" / "muxtower" / "__init__.py")
    elif where == "uvx":
        machine.prefix = str(machine.home / ".cache" / "uv" / "archive-v0" / "a1b2c3")
        machine.module_file = f"{machine.prefix}/lib/python3.12/site-packages/muxtower/__init__.py"
    elif where == "pipx-run":
        machine.prefix = str(machine.home / ".local" / "pipx" / ".cache" / "d4e5f6")
        machine.module_file = f"{machine.prefix}/lib/python3.12/site-packages/muxtower/__init__.py"
    else:
        machine.inside_claude = True
    ctx = machine.context()
    assert said in service.current(ctx)
    assert [o.key for o in service.options(ctx)] == ["later"]
    assert not service.apply(ctx, Option("install", "Install it")).ok
    assert not unit_path(machine.env, machine.home).exists()
    assert all(c[2] == "show-environment" or c[0] != "systemctl" for c in machine.system.calls)


def test_setups_own_unit_can_be_removed_from_an_install_that_cannot_write_it_again(tmp_path: Path) -> None:
    machine = linux(tmp_path, answers=["2"], enabled=True)
    machine.module_file = str(machine.home / "code" / "muxtower" / "daemon" / "src" / "muxtower" / "__init__.py")
    path = unit_path(machine.env, machine.home)
    path.parent.mkdir(parents=True)
    path.write_text(unit("/usr/bin/python3", {"PATH": "/usr/bin"}))
    ctx = machine.context()
    assert [o.key for o in service.options(ctx)] == ["keep", "remove"]
    assert not service.apply(ctx, Option("install", "Update it")).ok and path.exists()
    run_step(ctx, service.SERVICE)  # Remove
    assert not path.exists() and machine.system.ran("systemctl", "--user", "disable", "muxtower.service")
