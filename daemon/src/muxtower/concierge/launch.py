"""How the concierge is started: on which runtime (one whose TOML has a `[concierge]` table,
`runtimes/concierge_config.py`), with what command line. Its runtime's `confine_args` come last, so nothing
before them widens what it may do, and the owner's `concierge.args` are dropped whole when they hold an option
the runtime reserves. New sessions' defaults (`launch.mode`, `launch.args`) are not applied: an option there
would reach the concierge too. It reaches MCP as any session of its runtime does, with its own session token."""

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from muxtower.config import ConciergeSettings
from muxtower.errors import Conflict
from muxtower.runtimes.concierge_config import ConciergeConfig
from muxtower.runtimes.spec import Runtime
from muxtower.teams.heads import events_head

logger = logging.getLogger("muxtower.concierge")

AUTOMATIC = ""  # `concierge.runtime`: the first shipped runtime here that can host it


def automatic(runtime: Runtime) -> bool:
    """A runtime automatic may pick: a shipped one that hosts the concierge. One of the owner's own hosts it only
    when `concierge.runtime` names it."""
    return runtime.config.concierge is not None and runtime.from_shipped


def hosts(runtimes: dict[str, Runtime]) -> dict[str, str]:
    """The runtimes that can host the concierge, by name, with their labels, in runtime order."""
    return {name: rt.config.display_label for name, rt in runtimes.items() if rt.config.concierge is not None}


def host_of(runtimes: dict[str, Runtime], wanted: str) -> ConciergeConfig | None:
    """The `[concierge]` of the runtime `concierge.runtime` names; automatic: the first shipped one that has one."""
    if wanted:
        return runtimes[wanted].config.concierge if wanted in runtimes else None
    return next((rt.config.concierge for rt in runtimes.values() if automatic(rt)), None)


def choose(runtimes: dict[str, Runtime], wanted: str, available: Callable[[Runtime], bool]) -> Runtime:
    """The runtime to start it on: the one `wanted` names, else the first shipped one that can host it and is
    installed. Conflict: none."""
    if wanted:
        runtime = runtimes.get(wanted)
        if runtime is None or runtime.config.concierge is None:
            raise Conflict(f"{wanted} cannot host the concierge here")
        return runtime
    found = next((rt for rt in runtimes.values() if automatic(rt) and available(rt)), None)
    if found is None:
        raise Conflict("no runtime that can host the concierge is installed here")
    return found


def reserved(arg: str, names: list[str]) -> str | None:
    """The reserved option `arg` is (as given, or `name=…`; a name ending in `*` is a prefix), else None."""
    name = arg.split("=", 1)[0]
    return next((r for r in names if (name.startswith(r[:-1]) if r.endswith("*") else name == r)), None)


def owner_args(args: list[str], host: ConciergeConfig) -> list[str]:
    """The owner's `concierge.args`; none when one is an option the runtime reserves (logged: which option only)."""
    for arg in args:
        if (name := reserved(arg, host.reserved_args)) is not None:
            logger.error("ignoring concierge.args: they hold %s, which muxtower sets itself for the concierge", name)
            return []
    return list(args)


def command(
    host: ConciergeConfig, *, model: str, instructions: Path | None, name: str, reachable: bool, extra: list[str]
) -> list[str]:
    """Its arguments: model (`model`, else the runtime's default; neither: none, the agent's own), instructions
    file, reachable under `name`, the owner's, then what confines it."""
    model = model or host.default_model or ""
    args = [a.replace("{model}", model) for a in host.model_args] if model else []
    if instructions is not None:
        args += [a.replace("{file}", str(instructions)) for a in host.instructions_args]
    if reachable:
        args += [a.replace("{name}", name) for a in host.reachable_args]
    return [*args, *owner_args(extra, host), *host.confine_args]


def restarted(why: str) -> str:
    """The first message of a concierge started again in place of a running one (an upgrade, a settings
    change): it tells the owner, whose earlier conversation with it is archived."""
    said = f"Restarted by muxtower for {why}"
    return f'{events_head()} {said}. Tell the owner in one line: "{said}; my earlier conversation is under Archived."'


def first_prompt(instructions: str | None, message: str | None) -> str | None:
    """What it is started with: `message`, after its instructions when its runtime takes no instructions file."""
    if instructions is None:
        return message
    return f"{events_head()} {instructions}" + (f"\n\n{message}" if message else "")


def setting_hooks(runtimes: dict[str, Runtime], settings: ConciergeSettings) -> dict[str, dict[str, Callable[[], Any]]]:
    """What the runtimes say of the concierge's rows (`SettingsService`): `concierge.runtime`'s choices (hidden
    while only one runtime can host it), and the reachable switch's label (hidden when the runtime it runs on,
    as set now, offers none)."""
    can = hosts(runtimes)

    def reachable() -> ConciergeConfig | None:
        host = host_of(runtimes, settings.runtime)
        return host if host is not None and host.reachable_args else None

    return {
        "choices": {"concierge.runtime": lambda: {AUTOMATIC: "Automatic", **can}},
        "hidden": {
            "concierge.runtime": lambda: len(can) <= 1,
            "concierge.remote_control": lambda: reachable() is None,
        },
        "label_of": {"concierge.remote_control": lambda: (host := reachable()) and host.reachable_label},
    }
