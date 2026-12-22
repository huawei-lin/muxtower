"""`muxtower setup`: a plain question-and-answer walk through what a machine needs: tmux and agents, a background
service, how the phone connects, pairing it. Run again, it shows each current value and changes only what is
picked. Offered by itself the first time a person runs `muxtower` here (`first_start`)."""

import argparse
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import muxtower
from muxtower.cli.client import LocalDaemon
from muxtower.cli.setup.check import CHECK
from muxtower.cli.setup.connection import CONNECTION
from muxtower.cli.setup.first_start import MARKER, OPT_OUT, agent_shell, ask_to_offer, mark, set_up, should_offer
from muxtower.cli.setup.pairing import PAIR
from muxtower.cli.setup.service import SERVICE
from muxtower.cli.setup.steps import Context, Step, pick_steps, report, run_steps
from muxtower.cli.setup.system import RealSystem
from muxtower.config import config_path, load_settings
from muxtower.infra.tmux import STARTED_INSIDE_CLAUDE

STEPS: list[Step] = [CHECK, SERVICE, CONNECTION, PAIR]

AGENT = (
    "Setup changes nothing here: it runs in an agent's shell (inside Claude Code or a muxtower session). "
    "Run `muxtower setup` in your own terminal."
)
NO_TERMINAL = (
    "Setup asks questions: run `muxtower setup` in a terminal. The same changes one by one: "
    "`muxtower expose lan`, `muxtower expose tailscale`, `muxtower pair`; the service: docs/install.md."
)


def real_context(daemon: LocalDaemon) -> Context:
    from muxtower.updates.install import stable_python

    return Context(
        daemon=daemon,
        load=load_settings,
        system=RealSystem(),
        ask=input,
        out=print,
        platform=sys.platform,
        env=dict(os.environ),
        home=Path.home(),
        now=lambda: datetime.now(UTC),
        clock=time.monotonic,
        sleep=time.sleep,
        python=stable_python(),
        prefix=sys.prefix,
        module_file=muxtower.__file__ or "",
        inside_claude=STARTED_INSIDE_CLAUDE,
    )


def _tty() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def setup(ctx: Context, tty: bool, step: str | None = None) -> int:
    steps = [s for s in STEPS if step is None or s.key == step]
    if agent_shell(ctx.env, ctx.inside_claude) or not tty:
        report(ctx, steps)
        ctx.say("", AGENT if agent_shell(ctx.env, ctx.inside_claude) else NO_TERMINAL)
        return 0
    if step is None and (ctx.settings.state_dir / MARKER).exists():
        steps = pick_steps(ctx, steps)
    if steps:
        run_steps(ctx, steps)
        mark(ctx.settings.state_dir, "finished", ctx.now())
    return 0


def cmd_setup(args: argparse.Namespace, daemon: LocalDaemon) -> int:
    return setup(real_context(daemon), _tty(), args.step)


def offer(ctx: Context, tty: bool, with_pair: bool) -> None:
    """Before `muxtower`, `run` or `pair` start anything: offers setup when nothing was set up here."""
    if not should_offer(ctx.env, tty, ctx.inside_claude, ctx.settings, config_path(dict(ctx.env)), ctx.daemon.running):
        return
    answer = ask_to_offer(ctx.ask)
    if answer is None:
        return
    if not answer:
        mark(ctx.settings.state_dir, "declined", ctx.now())
        ctx.say("Run `muxtower setup` any time.")
        return
    run_steps(ctx, [s for s in STEPS if with_pair or s is not PAIR])
    mark(ctx.settings.state_dir, "finished", ctx.now())
    ctx.say("")


def offer_first(daemon: LocalDaemon, with_pair: bool) -> None:
    """The cheap checks first (a terminal, the opt-out, an agent's shell, files on disk): the context, which reads
    how muxtower was installed, is built only when setup could be offered."""
    env = dict(os.environ)
    tty = _tty()
    if not tty or env.get(OPT_OUT) or agent_shell(env, STARTED_INSIDE_CLAUDE):
        return
    if set_up(daemon.settings, config_path(env)):
        return
    offer(real_context(daemon), tty, with_pair)


def add_setup_parser(sub: Any) -> None:
    p = sub.add_parser("setup", help="set up this machine: checks, background service, phone connection, pairing")
    p.add_argument("step", nargs="?", choices=[s.key for s in STEPS], help="go to one step")
    p.set_defaults(func=cmd_setup)
