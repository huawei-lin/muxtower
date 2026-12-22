"""The systemd user unit: written, enabled, started only when no daemon holds the port; linger without sudo."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

from muxtower.cli.setup.files import write_atomic
from muxtower.cli.setup.managed import unit_path
from muxtower.cli.setup.steps import Context, Outcome, wait_up, yes
from muxtower.cli.setup.system import UNIT
from muxtower.cli.setup.units import carried, unit

if TYPE_CHECKING:
    from muxtower.cli.setup.service import State

USER = ["systemctl", "--user"]


def reachable(ctx: Context) -> bool:
    return ctx.system.run([*USER, "show-environment"]).ok


def status(ctx: Context) -> tuple[bool, bool]:
    """(enabled, running) as systemd says."""
    enabled = ctx.system.run([*USER, "is-enabled", UNIT]).stdout.strip() == "enabled"
    running = ctx.system.run([*USER, "is-active", UNIT]).stdout.strip() == "active"
    return enabled, running


def linger(ctx: Context) -> bool | None:
    done = ctx.system.run(["loginctl", "show-user", ctx.system.user(), "--property=Linger", "--value"])
    return {"yes": True, "no": False}.get(done.stdout.strip()) if done.ok else None


def text(ctx: Context, env: Mapping[str, str] | None = None) -> str:
    return unit(ctx.python, carried(ctx.env).env if env is None else env)


def install(ctx: Context, now: "State", env: Mapping[str, str]) -> Outcome:
    path = unit_path(ctx.env, ctx.home)
    wanted = text(ctx, env)
    lines: list[str] = []
    changed = not path.exists() or path.read_text() != wanted
    if changed:
        write_atomic(path, wanted.encode(), 0o644)
        lines.append(f"Wrote {path}")
        if not ctx.system.run([*USER, "daemon-reload"]).ok:
            return Outcome(False, [*lines, "systemctl --user daemon-reload failed."])
    else:
        lines.append(f"{path} is up to date")
    if not now.enabled:
        if not ctx.system.run([*USER, "enable", UNIT]).ok:
            return Outcome(False, [*lines, f"systemctl --user enable {UNIT} failed."])
        lines.append("Enabled: it starts when you log in.")
    if now.running:
        if changed:
            lines.append(
                "The service runs the daemon now; the change applies when it restarts: "
                "`systemctl --user restart muxtower` when convenient (sessions keep running)."
            )
    elif ctx.daemon.running():
        lines += [
            "A daemon not run by the service holds the port; it keeps running, and the service takes over at "
            "the next login or boot.",
            "To switch now: stop that daemon, then `systemctl --user start muxtower`.",
        ]
    elif ctx.system.run([*USER, "start", UNIT]).ok and wait_up(ctx):
        lines.append(f"Started; logs: journalctl --user -u muxtower (address {ctx.settings.local_url}).")
    else:
        return Outcome(False, [*lines, "It did not start: journalctl --user -u muxtower says why."])
    lines += _linger(ctx, now.linger)
    return Outcome(True, lines)


def _linger(ctx: Context, on: bool | None) -> list[str]:
    if on is not False:
        return []
    if not yes(ctx, "Keep muxtower running while you are logged out and after a reboot (linger)?", True):
        return ["Linger off: muxtower runs while you are logged in."]
    if ctx.system.run(["loginctl", "--no-ask-password", "enable-linger"]).ok:
        return ["Linger on: muxtower keeps running while you are logged out and starts at boot."]
    return [
        f"Linger needs an administrator here: run `sudo loginctl enable-linger {ctx.system.user()}`. "
        "Until then muxtower runs only while you are logged in."
    ]


def remove(ctx: Context, running: bool) -> Outcome:
    path = unit_path(ctx.env, ctx.home)
    lines: list[str] = []
    if running and yes(ctx, "Stop the running daemon now? Your sessions keep running in tmux.", False):
        if ctx.system.run([*USER, "stop", UNIT]).ok:
            lines.append("Stopped the daemon.")
            running = False
    ctx.system.run([*USER, "disable", UNIT])
    path.unlink(missing_ok=True)
    ctx.system.run([*USER, "daemon-reload"])
    lines.append(f"Removed {path}.")
    if running:
        lines.append("The daemon keeps running until it stops; it no longer starts at login.")
    if linger(ctx):
        lines.append(f"Linger stays on (other services may use it): `loginctl disable-linger {ctx.system.user()}`.")
    return Outcome(True, lines)
