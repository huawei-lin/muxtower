"""Install and reload macOS LaunchAgents backed by MuxTowerAgent.app."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from muxtower.infra.macos_launcher import (
    BUNDLE_ID,
    DEFAULT_SIGN_IDENTITY,
    EXECUTABLE_NAME,
    AgentAppResult,
    app_bundle_path,
    ensure_agent_app,
)
from muxtower.infra.tmux import DEFAULT_SOCKET, inside_claude

DAEMON_LABEL = "dev.muxtower.daemon"
TMUX_LABEL = "dev.muxtower.tmux"
PRIVACY_HINT = (
    "Grant macOS Privacy & Security permissions to MuxTowerAgent "
    "(~/Library/Application Support/muxtower/MuxTowerAgent.app); "
    "for Chrome DevTools, enable chrome://inspect/#remote-debugging."
)


class ServiceInstallError(RuntimeError):
    """Raised when installing or loading the macOS LaunchAgents fails."""


@dataclass(frozen=True)
class TmuxServerState:
    running: bool
    pid: int | None
    ppid: int | None
    panes: int
    managed: bool


@dataclass(frozen=True)
class ServiceInstallResult:
    app: AgentAppResult
    daemon_plist: Path
    tmux_plist: Path
    daemon_reloaded: bool
    tmux_reloaded: bool
    legacy_tmux_stopped: bool
    legacy_tmux_warning: str | None


def launch_agents_dir(home: Path | None = None) -> Path:
    return (home or Path.home()) / "Library" / "LaunchAgents"


def logs_dir(home: Path | None = None) -> Path:
    return (home or Path.home()) / "Library" / "Logs"


def _clean_env(env: dict[str, str] | None = None) -> dict[str, str]:
    src = os.environ if env is None else env
    return {k: v for k, v in src.items() if k not in ("TMUX", "TMUX_PANE") and not inside_claude(k)}


def merge_path(existing_path: str | None, env_path: str | None, home: Path) -> str:
    """Merge standard macOS tool paths, existing plist PATH, and current shell PATH without duplicates."""
    defaults = [str(home / ".local" / "bin"), "/opt/homebrew/bin", "/usr/local/bin"]
    tail = ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    seen: set[str] = set()
    merged: list[str] = []
    for raw in (*defaults, *(existing_path or "").split(":"), *(env_path or "").split(":"), *tail):
        entry = raw.strip()
        if entry and entry not in seen:
            seen.add(entry)
            merged.append(entry)
    return ":".join(merged)


def read_existing_path(plist_path: Path) -> str | None:
    if not plist_path.is_file():
        return None
    try:
        with plist_path.open("rb") as fh:
            data = plistlib.load(fh)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return None
    env_vars = data.get("EnvironmentVariables")
    if isinstance(env_vars, dict):
        path_val = env_vars.get("PATH")
        if isinstance(path_val, str):
            return path_val
    return None


def daemon_plist_data(launcher: Path, muxtower_bin: str, path_env: str, log_file: Path) -> dict[str, Any]:
    return {
        "AssociatedBundleIdentifiers": BUNDLE_ID,
        "EnvironmentVariables": {"PATH": path_env},
        "KeepAlive": True,
        "Label": DAEMON_LABEL,
        "ProgramArguments": [str(launcher), "--", muxtower_bin, "serve"],
        "RunAtLoad": True,
        "StandardErrorPath": str(log_file),
        "StandardOutPath": str(log_file),
    }


def tmux_plist_data(launcher: Path, tmux_bin: str, tmux_socket: str, path_env: str, log_file: Path) -> dict[str, Any]:
    return {
        "AssociatedBundleIdentifiers": BUNDLE_ID,
        "EnvironmentVariables": {"PATH": path_env},
        "KeepAlive": True,
        "Label": TMUX_LABEL,
        "ProgramArguments": [str(launcher), "--tmux-server", tmux_bin, tmux_socket],
        "RunAtLoad": True,
        "StandardErrorPath": str(log_file),
        "StandardOutPath": str(log_file),
        "ThrottleInterval": 2,
    }


def _tmux_base(tmux_bin: str, socket: str) -> list[str]:
    return [tmux_bin] if socket == DEFAULT_SOCKET else [tmux_bin, "-L", socket]


def inspect_tmux_server(
    tmux_bin: str,
    socket: str,
    *,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    env: dict[str, str] | None = None,
) -> TmuxServerState:
    """Inspect whether a tmux server is already listening on `socket` and whether MuxTowerAgent owns it."""
    clean = _clean_env(env)
    try:
        shown = run(
            [*_tmux_base(tmux_bin, socket), "display-message", "-p", "#{pid}"],
            capture_output=True,
            text=True,
            check=False,
            env=clean,
        )
    except OSError:
        return TmuxServerState(False, None, None, 0, False)
    raw_pid = shown.stdout.strip() if shown.returncode == 0 else ""
    if not raw_pid.isdigit():
        return TmuxServerState(False, None, None, 0, False)
    pid = int(raw_pid)

    panes_out = run(
        [*_tmux_base(tmux_bin, socket), "list-panes", "-a", "-F", "#{pane_id}"],
        capture_output=True,
        text=True,
        check=False,
        env=clean,
    )
    panes = len([line for line in panes_out.stdout.splitlines() if line.strip()]) if panes_out.returncode == 0 else 0

    ppid: int | None = None
    managed = False
    try:
        ps_ppid = run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True, check=False)
        if ps_ppid.returncode == 0 and ps_ppid.stdout.strip().isdigit():
            ppid = int(ps_ppid.stdout.strip())
            if ppid > 1:
                ps_comm = run(["ps", "-o", "comm=", "-p", str(ppid)], capture_output=True, text=True, check=False)
                parent_comm = ps_comm.stdout.strip() if ps_comm.returncode == 0 else ""
                managed = Path(parent_comm).name == EXECUTABLE_NAME
    except OSError:
        pass
    return TmuxServerState(True, pid, ppid, panes, managed)


def _write_if_changed(path: Path, data: dict[str, Any]) -> bool:
    payload = plistlib.dumps(data, sort_keys=True)
    if path.is_file() and path.read_bytes() == payload:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return True


def _launchctl_loaded(domain: str, label: str, run: Callable[..., subprocess.CompletedProcess[str]]) -> bool:
    res = run(["launchctl", "print", f"{domain}/{label}"], capture_output=True, text=True, check=False)
    return res.returncode == 0


def _reload_agent(
    domain: str,
    label: str,
    plist_path: Path,
    *,
    force_bootstrap: bool,
    kickstart_if_unchanged: bool,
    run: Callable[..., subprocess.CompletedProcess[str]],
    sleep: Callable[[float], None],
) -> bool:
    loaded = _launchctl_loaded(domain, label, run)
    if not force_bootstrap and loaded:
        if not kickstart_if_unchanged:
            return False
        res = run(["launchctl", "kickstart", "-k", f"{domain}/{label}"], capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise ServiceInstallError(f"launchctl kickstart {label} failed: {(res.stderr or res.stdout).strip()}")
        return True

    if loaded:
        run(["launchctl", "bootout", f"{domain}/{label}"], capture_output=True, text=True, check=False)
        for _ in range(15):
            if not _launchctl_loaded(domain, label, run):
                break
            sleep(0.1)

    res = run(["launchctl", "bootstrap", domain, str(plist_path)], capture_output=True, text=True, check=False)
    if res.returncode != 0:
        sleep(0.5)
        res = run(["launchctl", "bootstrap", domain, str(plist_path)], capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise ServiceInstallError(f"launchctl bootstrap {label} failed: {(res.stderr or res.stdout).strip()}")
    return True


def install_macos_service(
    *,
    muxtower_bin: str,
    tmux_bin: str,
    tmux_socket: str = "muxtower",
    home: Path | None = None,
    force: bool = False,
    sign_identity: str = DEFAULT_SIGN_IDENTITY,
    restart_tmux: bool = False,
    load: bool = True,
    uid: int | None = None,
    env: dict[str, str] | None = None,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    sleep: Callable[[float], None] = time.sleep,
) -> ServiceInstallResult:
    """Install MuxTowerAgent.app and the daemon + tmux LaunchAgents on macOS."""
    home_dir = home or Path.home()
    resolved_tmux = shutil.which(tmux_bin) or tmux_bin if os.sep not in tmux_bin else tmux_bin
    app = ensure_agent_app(app_bundle_path(home_dir), force=force, sign_identity=sign_identity, run=run)

    agents_dir = launch_agents_dir(home_dir)
    log_dir = logs_dir(home_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    daemon_plist_path = agents_dir / f"{DAEMON_LABEL}.plist"
    tmux_plist_path = agents_dir / f"{TMUX_LABEL}.plist"

    existing_path = read_existing_path(daemon_plist_path) or read_existing_path(tmux_plist_path)
    env_path = (os.environ if env is None else env).get("PATH")
    path_env = merge_path(existing_path, env_path, home_dir)

    tmux_changed = _write_if_changed(
        tmux_plist_path,
        tmux_plist_data(app.executable_path, resolved_tmux, tmux_socket, path_env, log_dir / "muxtower-tmux.log"),
    )
    daemon_changed = _write_if_changed(
        daemon_plist_path,
        daemon_plist_data(app.executable_path, muxtower_bin, path_env, log_dir / "muxtower.log"),
    )

    state = inspect_tmux_server(resolved_tmux, tmux_socket, run=run, env=env)
    legacy_stopped = False
    legacy_warning: str | None = None
    if state.running and not state.managed:
        if state.panes == 0 or restart_tmux:
            run(
                [*_tmux_base(resolved_tmux, tmux_socket), "kill-server"],
                capture_output=True,
                text=True,
                check=False,
                env=_clean_env(env),
            )
            legacy_stopped = True
        else:
            socket_flag = "" if tmux_socket == DEFAULT_SOCKET else f" -L {tmux_socket}"
            legacy_warning = (
                f"Existing unmanaged tmux server on socket '{tmux_socket}' (pid {state.pid}, {state.panes} active "
                f"pane{'s' if state.panes != 1 else ''}) was left running to preserve live sessions. "
                f"Run `tmux{socket_flag} kill-server` or `muxtower daemon install --restart-tmux` "
                "when ready to cut over."
            )

    tmux_reloaded = False
    daemon_reloaded = False
    if load:
        domain = f"gui/{os.getuid() if uid is None else uid}"
        tmux_reloaded = _reload_agent(
            domain,
            TMUX_LABEL,
            tmux_plist_path,
            force_bootstrap=tmux_changed or app.rebuilt or restart_tmux or legacy_stopped,
            kickstart_if_unchanged=False,
            run=run,
            sleep=sleep,
        )
        daemon_reloaded = _reload_agent(
            domain,
            DAEMON_LABEL,
            daemon_plist_path,
            force_bootstrap=daemon_changed or app.rebuilt,
            kickstart_if_unchanged=True,
            run=run,
            sleep=sleep,
        )

    return ServiceInstallResult(
        app=app,
        daemon_plist=daemon_plist_path,
        tmux_plist=tmux_plist_path,
        daemon_reloaded=daemon_reloaded,
        tmux_reloaded=tmux_reloaded,
        legacy_tmux_stopped=legacy_stopped,
        legacy_tmux_warning=legacy_warning,
    )
