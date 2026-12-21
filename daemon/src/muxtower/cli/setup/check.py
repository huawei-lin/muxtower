"""Step 1: what this machine has for muxtower: tmux, and the agents (each runtime's binary on the PATH)."""

from muxtower.cli.serve import INSIDE_CLAUDE_WARNING
from muxtower.cli.setup.steps import Context, Option, Outcome, Step
from muxtower.infra.requirements import tmux_missing
from muxtower.runtimes.spec import load_runtimes


def agents(ctx: Context) -> tuple[list[str], list[str]]:
    """(found, not found): each runtime's command, as its runtime file names it."""
    found: list[str] = []
    missing: list[str] = []
    for runtime in load_runtimes(ctx.settings.config_dir / "runtimes").values():
        binary = runtime.config.binary
        if binary in found or binary in missing:
            continue
        (found if ctx.system.which(binary) else missing).append(binary)
    return found, missing


def current(ctx: Context) -> str:
    missing = tmux_missing(ctx.system.which("tmux") is not None, ctx.platform, ctx.system.which)
    found, absent = agents(ctx)
    said = [missing or "tmux found"]
    if found:
        said.append(f"agents found: {', '.join(found)}")
        if absent:
            said.append(f"not found: {', '.join(absent)}")
    else:
        said.append(f"no agent found (looked for: {', '.join(absent)})")
    return "; ".join(said)


def options(ctx: Context) -> list[Option]:
    return [Option("continue", "Continue"), Option("again", "Check again", "after installing something")]


def apply(ctx: Context, option: Option) -> Outcome:
    lines = [f"Now: {current(ctx)}"] if option.key == "again" else []
    if ctx.inside_claude:
        lines.append(f"warning: {INSIDE_CLAUDE_WARNING}")
    return Outcome(True, lines)


CHECK = Step("check", "Checks", "Go on?", current, options, apply)
