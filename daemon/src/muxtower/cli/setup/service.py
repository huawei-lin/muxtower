"""Step 2: muxtower as a background service: a systemd user unit (+ linger) on Linux, a launchd agent on macOS.

Setup never stops or restarts a daemon without asking (default no), and never starts the service while another
daemon holds the port: it would fail to bind and be started again and again. It never runs sudo; linger it cannot
turn on itself is said with the command to run."""

import os
from dataclasses import dataclass
from pathlib import Path

from muxtower.cli.setup import linux, macos
from muxtower.cli.setup.managed import brew_plist, ours, plist_path, unit_path
from muxtower.cli.setup.steps import Context, Option, Outcome, Step
from muxtower.cli.setup.units import carried

MANUAL = "To set it up by hand: docs/install.md, Run it as a service."


@dataclass(frozen=True)
class State:
    kind: str  # "systemd", "launchd", or "" where setup cannot install one
    path: Path | None
    exists: bool = False
    ours: bool = False
    enabled: bool = False
    running: bool = False  # the service manager runs it now
    linger: bool | None = None
    blocker: str = ""  # why setup cannot install one here


def install_problem(ctx: Context) -> str:
    """Why this muxtower cannot be the one a service runs; "" when it can."""
    module, prefix = os.path.realpath(ctx.module_file), os.path.realpath(ctx.prefix)
    if not module.startswith(prefix + os.sep):
        return "muxtower runs from a source checkout or an editable install here, which a service should not run"
    cache = os.path.realpath(ctx.env.get("XDG_CACHE_HOME") or ctx.home / ".cache")
    parts = Path(prefix).parts
    temporary = (prefix + os.sep).startswith((cache + os.sep, os.path.realpath(ctx.temp_dir) + os.sep))
    if temporary or ".cache" in parts or "Caches" in parts:
        return (
            "muxtower is installed for this run only (uvx, pipx run): install it with pipx, uv tool or brew first, "
            "then run `muxtower setup` again"
        )
    return ""


def blocker(ctx: Context) -> str:
    if ctx.inside_claude:
        return "setup runs inside Claude Code; run it in your own terminal"
    if ctx.platform != "darwin" and not ctx.platform.startswith("linux"):
        return "setup installs a service on Linux (systemd) and macOS (launchd) only"
    return install_problem(ctx)


def state(ctx: Context) -> State:
    why = blocker(ctx)
    if ctx.platform == "darwin":
        path = plist_path(ctx.home)
        if brew_plist(ctx.home).exists():
            return State("launchd", brew_plist(ctx.home), exists=True)
        found = macos.status(ctx) if path.exists() else (False, False)
        return State("launchd", path, path.exists(), ours(path), found[0], found[1], None, why)
    if ctx.platform.startswith("linux"):
        path = unit_path(ctx.env, ctx.home)
        reachable = not ctx.inside_claude and linux.reachable(ctx)
        if not why and not reachable:
            why = "no systemd user manager here (a container, WSL, or no login session)"
        if not reachable or (why and not ours(path)):
            return State("systemd", path, path.exists(), ours(path), blocker=why)
        enabled, running = linux.status(ctx) if path.exists() else (False, False)
        return State("systemd", path, path.exists(), ours(path), enabled, running, linux.linger(ctx), why)
    return State("", None, blocker=why)


def describe(ctx: Context, now: State) -> str:
    if now.path is not None and now.path.name.startswith("homebrew."):
        return "brew services runs muxtower (left to brew)"
    if now.exists and not now.ours:
        return f"a service file you wrote is there, left alone ({now.path})"
    if now.blocker and not now.exists:
        return f"not available: {now.blocker}"
    if not now.exists:
        return "not installed"
    if now.running:
        said = f"installed ({now.kind}), running"
    elif now.kind == "systemd" and not now.enabled:
        said = f"installed ({now.kind}), not enabled"
    elif ctx.daemon.running():
        said = f"installed ({now.kind}), not running; a daemon not run by the service holds the port"
    else:
        said = f"installed ({now.kind}), not running"
    if now.linger is not None:
        said += "; runs while logged out (linger)" if now.linger else "; only while you are logged in (no linger)"
    return said


def current(ctx: Context) -> str:
    return describe(ctx, state(ctx))


def options(ctx: Context) -> list[Option]:
    now = state(ctx)
    later = Option("later", "Not now", "start it with `muxtower run` as before")
    if now.exists and not now.ours:
        return [Option("keep", "Keep as it is")]
    if now.blocker and not now.exists:
        return [later]
    if not now.exists:
        what = "systemd user unit" if now.kind == "systemd" else "launchd agent"
        return [Option("install", "Install it", f"a {what}: starts at login, started again if it stops"), later]
    keep = Option("keep", "Keep as it is")
    remove = Option("remove", "Remove it", "your sessions keep running in tmux")
    if now.blocker:  # setup's own file, from an install that cannot write it again: keep it or remove it
        return [keep, remove] if not ctx.inside_claude else [keep]
    return [keep, Option("install", "Update it", "write it again with this install's paths and this terminal's PATH"),
            remove]  # fmt: skip


def apply(ctx: Context, option: Option) -> Outcome:
    if option.key in ("keep", "later"):
        return Outcome(True)
    now = state(ctx)
    systemd = now.kind == "systemd"
    if option.key == "remove" and now.ours and not ctx.inside_claude:  # removing setup's own file needs no install
        return linux.remove(ctx, now.running) if systemd else macos.remove(ctx, now.running)
    if now.blocker:
        lines = [f"Not available: {now.blocker}.", MANUAL]
        if now.kind == "systemd" and option.key == "install" and not ctx.inside_claude and not install_problem(ctx):
            try:
                lines += ["", "The unit setup would write:", *linux.text(ctx).splitlines()]
            except ValueError as exc:
                lines.append(str(exc))
        return Outcome(False, lines)
    if now.exists and not now.ours:
        return Outcome(False, [f"{now.path} was not written by setup: remove it first, or keep it."])
    found = carried(ctx.env)
    told = [f"Carries: {', '.join(found.env)}"] + [f"PATH leaves out {d}" for d in found.dropped]
    try:
        done = (linux.install if systemd else macos.install)(ctx, now, found.env)
    except (OSError, ValueError) as exc:
        return Outcome(False, [f"Not installed: {exc}", MANUAL])
    return Outcome(done.ok, done.lines + told)


SERVICE = Step(
    "service",
    "Background service",
    "Run muxtower in the background, started at login?",
    current,
    options,
    apply,
)
