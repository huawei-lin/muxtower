"""The launchd agent: written, loaded only when no daemon holds the port (RunAtLoad starts it at once)."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

from muxtower.cli.setup.files import write_atomic
from muxtower.cli.setup.managed import plist_path
from muxtower.cli.setup.steps import Context, Outcome, wait_up, yes
from muxtower.cli.setup.system import LABEL
from muxtower.cli.setup.units import plist

if TYPE_CHECKING:
    from muxtower.cli.setup.service import State


def _target(ctx: Context) -> str:
    return f"gui/{ctx.system.uid()}"


def _job(ctx: Context) -> str:
    return f"{_target(ctx)}/{LABEL}"


def status(ctx: Context) -> tuple[bool, bool]:
    """(loaded, running) as launchd says: loaded counts as enabled; running when it has a process."""
    done = ctx.system.run(["launchctl", "print", _job(ctx)])
    if not done.ok:
        return False, False
    return True, any(line.strip().startswith("pid = ") for line in done.stdout.splitlines())


def install(ctx: Context, now: "State", env: Mapping[str, str]) -> Outcome:
    path = plist_path(ctx.home)
    wanted = plist(ctx.python, env, str(ctx.settings.state_dir / "daemon.log"))
    lines: list[str] = []
    changed = not path.exists() or path.read_bytes() != wanted
    if changed:
        write_atomic(path, wanted, 0o644)
        lines.append(f"Wrote {path}")
    else:
        lines.append(f"{path} is up to date")
    bootstrap = f"launchctl bootstrap {_target(ctx)} {path}"
    if now.running:
        if changed:
            lines.append(
                "launchd runs the daemon now; the change applies when it is loaded again: "
                f"`launchctl bootout {_job(ctx)} && {bootstrap}` when convenient (sessions keep running)."
            )
        return Outcome(True, lines)
    if ctx.daemon.running():
        lines += [
            "A daemon not run by launchd holds the port; it keeps running, and the agent takes over at your next "
            "login.",
            f"To switch now: stop that daemon, then `{bootstrap}`.",
        ]
        return Outcome(True, lines)
    if now.enabled:  # loaded, no process: it stopped; nothing runs to be stopped by loading it again
        ctx.system.run(["launchctl", "bootout", _job(ctx)])
    if not ctx.system.run(["launchctl", "bootstrap", _target(ctx), str(path)]).ok or not wait_up(ctx):
        return Outcome(False, [*lines, f"It did not start: see {ctx.settings.state_dir / 'daemon.log'}."])
    lines.append(f"Started; it starts at each login. Log: {ctx.settings.state_dir / 'daemon.log'}.")
    lines.append("It runs while you are logged in (macOS has no linger for login agents).")
    return Outcome(True, lines)


def remove(ctx: Context, running: bool) -> Outcome:
    path = plist_path(ctx.home)
    lines: list[str] = []
    loaded, _ = status(ctx)
    if loaded and (not running or yes(ctx, "Stop the running daemon now? Your sessions keep running in tmux.", False)):
        ctx.system.run(["launchctl", "bootout", _job(ctx)])
        lines.append("Unloaded it" + (" and stopped the daemon." if running else "."))
        running = False
    path.unlink(missing_ok=True)
    lines.append(f"Removed {path}.")
    if loaded and running:
        lines.append("The daemon keeps running until you log out; it no longer starts at login.")
    return Outcome(True, lines)
