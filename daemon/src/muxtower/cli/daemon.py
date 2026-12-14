"""`muxtower daemon install`: install the macOS LaunchAgents and MuxTowerAgent.app wrapper."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

from muxtower.config import load_settings
from muxtower.infra.macos_launcher import DEFAULT_SIGN_IDENTITY, AgentAppError
from muxtower.infra.macos_service import PRIVACY_HINT, ServiceInstallError, install_macos_service

_TMUX_FALLBACKS = ("/opt/homebrew/bin/tmux", "/usr/local/bin/tmux")


def _resolve_muxtower_bin() -> str:
    if found := shutil.which("muxtower"):
        return found
    argv0 = sys.argv[0] if sys.argv else ""
    if argv0 and os.path.isfile(argv0) and os.access(argv0, os.X_OK):
        return os.path.abspath(argv0)
    candidate = Path.home() / ".local" / "bin" / "muxtower"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    return argv0 or "muxtower"


def _resolve_tmux_bin() -> str | None:
    if found := shutil.which("tmux"):
        return found
    for candidate in _TMUX_FALLBACKS:
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def add_daemon_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    daemon = sub.add_parser("daemon", help="install or manage the background daemon service")
    daemon_sub = daemon.add_subparsers(dest="daemon_command", required=True)

    install = daemon_sub.add_parser(
        "install",
        help="install macOS LaunchAgents with the MuxTowerAgent.app TCC wrapper",
    )
    install.add_argument(
        "--force",
        action="store_true",
        help="rebuild and re-sign MuxTowerAgent.app even when its launcher source is unchanged",
    )
    install.add_argument(
        "--sign",
        default=DEFAULT_SIGN_IDENTITY,
        metavar="IDENTITY",
        help="codesign identity for MuxTowerAgent.app (default: ad-hoc '-')",
    )
    install.add_argument(
        "--restart-tmux",
        action="store_true",
        help="replace an existing unmanaged tmux server even when it has active sessions",
    )
    install.add_argument(
        "--no-load",
        action="store_true",
        help="write MuxTowerAgent.app and plist files without loading them via launchctl",
    )
    install.set_defaults(func=cmd_daemon_install)


def cmd_daemon_install(args: argparse.Namespace) -> int:
    if sys.platform != "darwin":
        print(
            "muxtower daemon install: macOS LaunchAgent installation is only supported on macOS; "
            "on Linux, use the systemd user unit in docs/install.md.",
            file=sys.stderr,
        )
        return 1

    tmux_bin = _resolve_tmux_bin()
    if tmux_bin is None:
        print("muxtower daemon install: tmux not found (install it with `brew install tmux` first)", file=sys.stderr)
        return 1

    settings = load_settings()
    try:
        result = install_macos_service(
            muxtower_bin=_resolve_muxtower_bin(),
            tmux_bin=tmux_bin,
            tmux_socket=settings.tmux_socket,
            force=bool(args.force),
            sign_identity=str(args.sign),
            restart_tmux=bool(args.restart_tmux),
            load=not bool(args.no_load),
        )
    except (AgentAppError, ServiceInstallError) as exc:
        print(f"muxtower daemon install: {exc}", file=sys.stderr)
        return 1

    app_state = "built" if result.app.rebuilt else "kept existing"
    print(f"MuxTowerAgent.app: {app_state} ({result.app.app_path})")
    print(f"LaunchAgents: {result.daemon_plist.name}, {result.tmux_plist.name}")
    if result.legacy_tmux_stopped:
        print(f"Replaced legacy unmanaged tmux server on socket '{settings.tmux_socket}'.")
    if result.legacy_tmux_warning:
        print(f"warning: {result.legacy_tmux_warning}", file=sys.stderr)
    print(PRIVACY_HINT)
    return 0
