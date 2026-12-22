"""`muxtower`: the one command.

muxtower                 status: daemon, live sessions (and those a restart interrupted, to start again)
muxtower run AGENT ...   start an agent in a managed tmux session (starts the daemon if needed)
muxtower attach [NAME]   open a live session in this terminal (one a restart interrupted is started again first)
muxtower pair            add a device with a one-time code (--join HUB: join a hub as a node)
muxtower expose lan       add a LAN address alongside loopback
muxtower expose tailscale HTTPS on your tailnet (tailscale serve), set as public_url
muxtower trigger NAME    fire one of your triggers from a script (--data FILE|-, --key KEY; --list)
muxtower setup           set up this machine: checks, background service, phone connection, pairing
muxtower serve           run the daemon in the foreground (for systemd, Docker)
muxtower daemon install  install macOS LaunchAgents with the MuxTowerAgent.app wrapper
muxtower --version       this install's version, and the hub links it speaks
"""

import argparse
import os
import shutil
import sqlite3
import sys
from collections import Counter

from muxtower import __version__
from muxtower.cli.client import Daemon, DaemonError, LocalDaemon
from muxtower.cli.daemon import add_daemon_parser
from muxtower.cli.expose import add_expose_parser
from muxtower.cli.pair import cmd_pair
from muxtower.cli.recover import offer, sessions_of, start_again
from muxtower.cli.serve import add_serve_parser
from muxtower.cli.setup import add_setup_parser, offer_first
from muxtower.cli.trigger import add_trigger_parser
from muxtower.config import load_settings
from muxtower.continuing.models import RestoredContinued
from muxtower.hooks.agy_install import LOCAL_HOOKS
from muxtower.infra.db import Database
from muxtower.nodes.protocol import OLDEST, PROTOCOL
from muxtower.sessions.models import Listing, Session
from muxtower.sources.remote_control.lineage_store import SqliteLineageStore


def _attach(session: Session) -> int:
    if not session.tmux_pane:
        print(f"{session.name} does not run in tmux here ({session.source}); open it in the app", file=sys.stderr)
        return 1
    tmux = shutil.which("tmux") or "tmux"
    socket = session.tmux_socket
    pane = session.tmux_pane
    base = ["tmux"] + (["-L", socket] if socket and socket != "default" else [])
    # Attach to the pane's session, then bring that exact pane forward (a session may have many).
    argv = [*base, "attach", "-t", pane, ";", "select-window", "-t", pane, ";", "select-pane", "-t", pane]
    env = {k: v for k, v in os.environ.items() if k != "TMUX"}  # allow attaching from inside tmux
    os.execve(tmux, argv, env)  # noqa: S606 - replaces this process with tmux attach


# How the summary line names those `muxtower` leaves out, by `Session.listing`.
LEFT_OUT = {Listing.ARCHIVED: "archived (in the app's Archived)", Listing.HIDDEN: "hidden"}


def _left_out(sessions: list[Session]) -> str | None:
    """One line counting the sessions that are not listed, or None when every one is."""
    counts = Counter(s.listing for s in sessions)
    return ", ".join(f"{counts[k]} {label}" for k, label in LEFT_OUT.items() if counts[k]) or None


def cmd_status(_: argparse.Namespace, daemon: Daemon) -> int:
    if not daemon.running():
        print(f"daemon: not running ({daemon.url}); `muxtower run <agent>` starts it\n")
        print(__doc__.split("\n", 2)[2] if __doc__ else "")
        return 0
    listed = sessions_of(daemon)
    sessions = [s for s in listed if s.listing is Listing.LISTED]
    running = daemon.request("GET", "/v1/health").get("version")
    print(
        f"daemon: muxtower {running} running at {daemon.url}"
        + (f", public at {daemon.settings.public_url}" if daemon.settings.public_url else "")
    )
    if running != __version__:
        print(f"  muxtower {__version__} is installed: restart the daemon to run it")
    hub = daemon.request("GET", "/v1/hub")
    if hub.get("url"):
        state = "connected" if hub["connected"] else f"not connected ({hub.get('error') or 'linking'})"
        print(f"node {hub['name']} of {hub['url']}: {state}")
        if hub.get("update"):
            print(f"  the hub runs muxtower {hub['update']}: pipx install --force muxtower=={hub['update']}")
    for node in daemon.request("GET", "/v1/nodes"):
        archived = f", {node['archived']} archived" if node.get("archived") else ""  # none from an older hub
        state = "online" if node["online"] else "offline"
        print(f"node {node['name']}: {state}, {node['sessions']} sessions{archived}")
        if node.get("update"):
            print(f"  runs muxtower {node['version']}; this daemon runs {node['update']}")
    if not sessions:
        print("no sessions; start one with `muxtower run claude`")
    for s in sessions:
        if s.interrupted_at and not s.sleeping:
            continue  # listed below, to start again
        flag = "!" if s.needs_attention else " "
        status = "sleeping" if s.sleeping else s.state
        print(f" {flag} {s.name:<24} {status:<17} {s.runtime:<12} {s.source}")
    if summary := _left_out(listed):
        print(f"  {summary}")
    offer(daemon, sessions)
    return 0


def cmd_run(args: argparse.Namespace, daemon: LocalDaemon) -> int:
    daemon.ensure_running()
    body = {"runtime": args.agent, "cwd": os.getcwd(), "name": args.name, "args": args.args}
    session = Session.model_validate(daemon.request("POST", "/v1/sessions", body))
    print(f"started {session.name} ({session.runtime})")
    if args.detach or not sys.stdin.isatty():
        print(f"attach with: muxtower attach {session.name}")
        return 0
    return _attach(session)


def cmd_attach(args: argparse.Namespace, daemon: Daemon) -> int:
    going = [s for s in sessions_of(daemon) if s.listing is not Listing.ARCHIVED]
    if args.name:  # a hidden one too, when named
        sessions = [s for s in going if args.name in (s.id, s.name) or args.name in s.name]
    else:
        sessions = [s for s in going if s.listing is Listing.LISTED]
    if not sessions:
        print("no matching session", file=sys.stderr)
        return 1
    if len(sessions) > 1:
        for i, s in enumerate(sessions, 1):
            print(f"  {i}. {s.name}  ({s.state}, {s.runtime})")
        choice = input("attach to: ").strip()
        if not choice.isdigit() or not 1 <= int(choice) <= len(sessions):
            return 1
        sessions = [sessions[int(choice) - 1]]
    session = sessions[0]
    if session.pane_stopped:
        session = next(iter(start_again(daemon, [session])), session)
        print(f"started {session.name} again")
    return _attach(session)


def cmd_forget_lineage(args: argparse.Namespace, _: LocalDaemon) -> int:
    """Forgets where Remote Control sessions came from (a fork placed wrong): worked out again at the next
    start. Works on this daemon's database directly; restart it after."""
    if not args.session_id and not args.all:
        print("muxtower: name a session id, or --all", file=sys.stderr)
        return 2
    db = Database(load_settings().db_path)
    try:
        gone = SqliteLineageStore(db).forget(None if args.all else args.session_id)
    except sqlite3.OperationalError as exc:
        print(f"muxtower: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()
    print(f"forgot {gone} session lineage{'s' if gone != 1 else ''}; restart the daemon to work them out again")
    return 0


def cmd_restore_continued(args: argparse.Namespace, daemon: Daemon) -> int:
    """Asks the running daemon (nothing is written behind its back): see `Continuer.restore`."""
    found = daemon.request("POST", "/v1/continued/restore", {"remote_id": args.session_id})
    restored = RestoredContinued.model_validate(found).session_ids
    for session_id in restored:
        print(f"kept under Archived again: {session_id} (Continue in terminal there retries it)")
    if not restored:
        print("nothing to restore: no failed Continue in terminal left a session unlisted")
    return 0


def _offers_setup(args: argparse.Namespace) -> bool:
    """The commands a person starts muxtower with: `muxtower`, `run`, `pair` (not --join, --leave, --revoke)."""
    if args.command == "pair":
        return not (args.join or args.leave or args.revoke)
    return args.command in (None, "run")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="muxtower", description="Approve and drive coding agents from your phone.")
    links = str(PROTOCOL) if OLDEST == PROTOCOL else f"{OLDEST}..{PROTOCOL}"
    p.add_argument("--version", action="version", version=f"muxtower {__version__} (hub link protocol {links})")
    sub = p.add_subparsers(dest="command")

    run = sub.add_parser("run", help="start an agent in a managed tmux session")
    run.add_argument("-n", "--name", help="display name (default: the directory name)")
    run.add_argument("-d", "--detach", action="store_true", help="do not attach")
    run.add_argument("agent", help="runtime or binary, e.g. claude, codex")
    run.add_argument("args", nargs=argparse.REMAINDER, help="passed to the agent")
    run.set_defaults(func=cmd_run)

    attach = sub.add_parser("attach", help="open a session in this terminal")
    attach.add_argument("name", nargs="?", help="session name, part of it, or id")
    attach.set_defaults(func=cmd_attach)

    pair = sub.add_parser("pair", help="add a device: QR code + one-time code")
    pair.add_argument("--url", help="address the device reaches this daemon at")
    pair.add_argument("--app", help="hosted app URL to open instead of the daemon's own UI")
    pair.add_argument("--lan", action="store_true", help="a QR code for the LAN address (`muxtower expose lan`)")
    pair.add_argument("--revoke", metavar="NAME", help="revoke a paired device instead")
    pair.add_argument("--join", metavar="HUB", help="join this daemon to a hub as a node, e.g. https://hub.example")
    pair.add_argument("--code", help="with --join: a pairing code made on the hub (`muxtower pair` there)")
    pair.add_argument("--leave", action="store_true", help="stop reporting to the hub this daemon joined")
    pair.set_defaults(func=cmd_pair)

    forget = sub.add_parser(
        "forget-lineage", help="forget where Remote Control sessions came from (a fork placed wrong); then restart"
    )
    forget.add_argument("session_id", nargs="?", help="its id (cse_…)")
    forget.add_argument("--all", action="store_true", help="every session's")
    forget.set_defaults(func=cmd_forget_lineage)

    restore = sub.add_parser(
        "restore-continued",
        help="keep under Archived again a session a failed Continue in terminal left unlisted (with a Retry)",
    )
    restore.add_argument("session_id", nargs="?", help="its Remote Control id (cse_…); none: each such one")
    restore.set_defaults(func=cmd_restore_continued)

    marks = sub.add_parser("marks", help="download vendor logos")
    marks.add_argument("action", choices=["fetch"])
    add_expose_parser(sub)

    add_trigger_parser(sub)

    add_serve_parser(sub)
    add_daemon_parser(sub)

    add_setup_parser(sub)

    hook = sub.add_parser("local-hook", help="install or remove a local event hook or MCP bridge")
    hook.add_argument("plugin", choices=LOCAL_HOOKS)
    hook.add_argument("action", choices=("install", "remove"))
    args = p.parse_args(argv)
    if args.command == "marks":
        from muxtower.runtimes.icons import RuntimeIcons
        from muxtower.runtimes.marks_client import download
        from muxtower.runtimes.vendor_marks import Marks

        result = Marks(load_settings().config_dir / "marks", download).change(True, RuntimeIcons())
        if result.error:
            print(result.error, file=sys.stderr)
            sys.exit(1)
        print(f"Vendor logos enabled ({len(result.logos)} installed).")
        return
    if args.command == "local-hook":
        try:
            LOCAL_HOOKS[args.plugin](args.action == "remove", load_settings().state_dir)
        except (OSError, ValueError):
            p.error("cannot update local hooks safely")
        return
    if args.command in ("serve", "daemon"):
        sys.exit(args.func(args))
    daemon = LocalDaemon(load_settings())
    try:
        if _offers_setup(args):
            offer_first(daemon, with_pair=args.command != "pair")
        sys.exit(getattr(args, "func", cmd_status)(args, daemon))
    except DaemonError as exc:
        print(f"muxtower: {exc}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
