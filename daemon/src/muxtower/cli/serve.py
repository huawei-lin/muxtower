"""`muxtower serve` (run the daemon in the foreground) and `muxtower openapi` (print the API contract)."""

import argparse
import json
import logging
import os
import re
import sys
from contextlib import ExitStack
from pathlib import Path

import uvicorn

from muxtower.app import create_app
from muxtower.cli.listeners import listeners
from muxtower.config import Settings, config_path, load_settings
from muxtower.infra.requirements import tmux_missing
from muxtower.infra.restart import RESTARTED_ENV, wait_for_port
from muxtower.infra.tmux import STARTED_INSIDE_CLAUDE, TmuxCli, drop_provider_env
from muxtower.lan.config import ConfigUnreadable
from muxtower.lan.config import read as read_lan
from muxtower.lan.live import LanServer
from muxtower.runtimes.spec import load_runtimes


class RedactTokenFilter(logging.Filter):
    """Access log lines include the request path, and so do uvicorn's own lines for WebSockets
    ("WebSocket /v1/stream?access_token=…" [accepted]): strip the token so it never reaches a log."""

    _pattern = re.compile(r"([?&]access_token=)[^&\s\"]+")

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(self._pattern.sub(r"\1[redacted]", a) if isinstance(a, str) else a for a in record.args)
        return True


def redact_logs() -> None:
    for name in ("uvicorn.access", "uvicorn.error"):  # requests; WebSockets
        logging.getLogger(name).addFilter(RedactTokenFilter())


# A dev daemon's own port: never the real one (8731), which a hub on the same machine holds. A dev app that
# proxied to 8731 there would talk to the live hub.
DEV_PORT = 8741


def add_serve_parser(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    p = sub.add_parser("serve", help="run the daemon in the foreground")
    p.add_argument("--config", type=Path, help="config.toml path")
    p.add_argument("--host", help="bind address (default 127.0.0.1)")
    p.add_argument("--port", type=int, help="port (default 8731)")
    p.add_argument("--public-url", help="https URL clients reach this daemon at (behind a proxy or tunnel)")
    p.add_argument("--allow-origin", action="append", help="origin of a separately hosted app (repeatable)")
    p.add_argument("--no-ui", action="store_true", help="do not serve the bundled web app")
    p.add_argument("--dev", action="store_true", help=f"keep state in ./.dev-state; port {DEV_PORT} unless --port")
    p.set_defaults(func=cmd_serve)


def _settings(args: argparse.Namespace) -> Settings:
    overrides = {
        "host": args.host,
        "port": args.port or (DEV_PORT if args.dev else None),
        "public_url": args.public_url,
        "cors.allowed_origins": args.allow_origin,
        "serve_ui": False if args.no_ui else None,
        "state_dir": Path(".dev-state").resolve() if args.dev else None,
    }
    return load_settings(config_file=args.config, overrides=overrides)


INSIDE_CLAUDE_WARNING = (
    "muxtower (or its tmux server) was started inside Claude Code, which may sandbox it: logins can't reach the "
    "Keychain. Start `muxtower serve` from a normal terminal, and restart its tmux server with "
    "`tmux -L muxtower kill-server` (this ends muxtower's sessions)."
)


HELD_WARNING = (
    "muxtower's tmux server has provider settings this daemon doesn't ({names}), and new sessions get them from it. "
    "To start sessions with this daemon's environment, restart the server with `tmux -L muxtower kill-server` "
    "(this ends muxtower's sessions)."
)


def inside_claude_code(settings: Settings, tmux: TmuxCli | None = None, inside: bool | None = None) -> str | None:
    """Started inside a Claude Code session (this daemon, or the tmux server it finds running): the provider
    settings that session passes on are kept from every agent (`drop_provider_env`, a running server's unset), and
    the warning to say, as unsetting them can't undo its sandbox. A server holding such settings that came from
    elsewhere (the owner's own) keeps them: the warning names them. None otherwise."""
    log = logging.getLogger("muxtower")
    runtimes = load_runtimes(settings.config_dir / "runtimes")
    patterns = sorted({p for rt in runtimes.values() for p in rt.config.inherited_provider_env})
    inside = STARTED_INSIDE_CLAUDE if inside is None else inside
    if dropped := drop_provider_env(patterns, inside):
        log.info(
            "not passing on the provider settings of the Claude Code session it started in: %s", ", ".join(dropped)
        )
    tidied = (tmux or TmuxCli()).tidy_server(settings.tmux_socket, patterns, inside)
    if tidied.unset:
        log.info("unset in the running tmux server, from a Claude Code session: %s", ", ".join(tidied.unset))
    if inside or tidied.marked:
        return INSIDE_CLAUDE_WARNING
    return HELD_WARNING.format(names=", ".join(tidied.held)) if tidied.held else None


def fixed_only(settings: Settings) -> bool:
    """Fixed LAN listeners without LAN mode (set up before it existed)."""
    try:
        return read_lan(settings.config_file or config_path()).mode is None
    except ConfigUnreadable:
        return False


GRACEFUL_SECONDS = 10  # open connections given this long when the daemon stops (an update's restart)


def cmd_serve(args: argparse.Namespace) -> int:
    settings = _settings(args)
    if settings.extra_hosts:
        print(
            f"warning: LAN listeners ({', '.join(settings.extra_hosts)}) use plain HTTP. "
            "Tokens travel unencrypted. Avoid shared Wi-Fi and use `muxtower expose tailscale` for HTTPS.",
            file=sys.stderr,
        )
        if fixed_only(settings):
            print("hint: `muxtower expose lan` makes LAN listeners follow network changes.", file=sys.stderr)
    elif settings.host not in ("127.0.0.1", "localhost", "::1") and not (settings.public_url or "").startswith(
        "https://"
    ):
        print(
            f"warning: listening on {settings.host} without an https public_url. Put HTTPS in front "
            "(Tailscale serve, Cloudflare Tunnel, Caddy): the app needs it to install and to push.",
            file=sys.stderr,
        )
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    redact_logs()
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per Remote Control poll otherwise
    if missing := tmux_missing(TmuxCli().installed()):  # it serves on: the app, pairing and nodes need no tmux
        logging.getLogger("muxtower").warning("%s", missing)
        print(f"warning: {missing}", file=sys.stderr)
    if warning := inside_claude_code(settings):
        logging.getLogger("muxtower").warning("%s", warning)
        print(f"warning: {warning}", file=sys.stderr)
    # Client addresses behind proxies are resolved by muxtower.net with its own trusted list.
    if os.environ.pop(RESTARTED_ENV, None):  # started again by an update: the old socket may linger a moment
        wait_for_port(settings.host, settings.port)
    app = create_app(settings)
    config = uvicorn.Config(
        app, host=settings.host, port=settings.port, proxy_headers=False, timeout_graceful_shutdown=GRACEFUL_SECONDS
    )
    server = LanServer(config)  # LAN mode adds and removes listeners on it as the network changes (`lan/`)
    restarter = app.state.restarter
    restarter.bind(lambda: setattr(server, "should_exit", True))
    fixed_warnings: list[str] = []
    try:
        if settings.extra_hosts:
            with ExitStack() as stack:
                try:
                    sockets = stack.enter_context(
                        listeners(settings.host, settings.port, settings.extra_hosts, fixed_warnings)
                    )
                except OSError as exc:
                    print(f"Cannot listen on {settings.host} port {settings.port}: {exc}", file=sys.stderr)
                    return 1
                app.state.lan.attach(server, {s.getsockname()[0] for s in sockets}, fixed_warnings, settings.host)
                server.run(sockets=sockets)
        else:
            app.state.lan.attach(server, {settings.host}, fixed_warnings, settings.host)
            server.run()
    finally:
        server.close_all()  # idempotent: before an update execs, no LAN listener is left open
    restarter.after_serve()  # execs when an update asked for it; else returns
    return 0


def print_openapi() -> None:
    """Dev entry point for `make contract` (not a user-facing subcommand)."""
    import tempfile

    with tempfile.TemporaryDirectory() as state:
        settings = load_settings(env={}, overrides={"state_dir": Path(state), "serve_ui": False})
        app = create_app(settings, run_loops=False)
        json.dump(app.openapi(), sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
