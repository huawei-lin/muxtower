"""Where setup's service files are, whether one is setup's own, and starting the service setup installed.

`muxtower run` and `muxtower pair` start the daemon when none answers: with this, through the service setup
installed and enabled (so the service manager owns it and restarts it), never a second, unmanaged one beside it."""

from collections.abc import Mapping
from pathlib import Path

from muxtower.cli.setup.system import LABEL, PLIST, UNIT, System
from muxtower.cli.setup.units import is_ours_plist, is_ours_unit


def unit_path(env: Mapping[str, str], home: Path) -> Path:
    config = Path(env["XDG_CONFIG_HOME"]) if env.get("XDG_CONFIG_HOME") else home / ".config"
    return config / "systemd" / "user" / UNIT


def plist_path(home: Path) -> Path:
    return home / "Library" / "LaunchAgents" / PLIST


def brew_plist(home: Path) -> Path:
    return home / "Library" / "LaunchAgents" / "homebrew.mxcl.muxtower.plist"


def ours(path: Path) -> bool:
    """The file is there and setup wrote it."""
    try:
        if path.suffix == ".plist":
            return is_ours_plist(path.read_bytes())
        return is_ours_unit(path.read_text())
    except OSError:
        return False


def start_installed(system: System, platform: str, env: Mapping[str, str], home: Path) -> str | None:
    """Starts the service setup installed, when there is one (systemd: enabled too); what started it, else None."""
    if platform == "darwin":
        path = plist_path(home)
        if not ours(path):
            return None
        target = f"gui/{system.uid()}"
        if system.run(["launchctl", "print", f"{target}/{LABEL}"]).ok:
            done = system.run(["launchctl", "kickstart", f"{target}/{LABEL}"])
        else:
            done = system.run(["launchctl", "bootstrap", target, str(path)])
        return "launchd" if done.ok else None
    if platform.startswith("linux"):
        if not ours(unit_path(env, home)):
            return None
        if system.run(["systemctl", "--user", "is-enabled", UNIT]).stdout.strip() != "enabled":
            return None
        return "systemd" if system.run(["systemctl", "--user", "start", UNIT]).ok else None
    return None
