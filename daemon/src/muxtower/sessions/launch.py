"""How a session is started: in the permission mode asked for (else the configured default, else the
agent's own settings: nothing added), with the configured default arguments, then what was asked for.

An agent starting a session (MCP `start_session`) may ask for a mode only up to the configured default
(or the agent's usual one), and never a dangerous one (no asking, or no sandbox) unless the owner allowed
it (`launch.agents_may_escalate`): otherwise an agent kept to asking could start one that is not."""

import os

from muxtower.errors import Conflict, ConflictCode, Forbidden, Invalid
from muxtower.runtimes.spec import PermissionMode, RuntimeConfig

AGENTS_OWN = "agent"  # no flag: the agent's own settings decide


def prepare_cwd(raw: str, *, create: bool = False) -> str:
    """Resolves a session's working folder; raises Conflict(DIRECTORY_MISSING) when absent unless `create` is set."""
    cwd = os.path.abspath(os.path.expanduser(raw))
    if os.path.isdir(cwd):
        return cwd
    if os.path.lexists(cwd):
        raise Invalid(f"not a directory: {cwd}")
    parent = os.path.dirname(cwd)
    while parent and parent != cwd:
        if os.path.lexists(parent):
            if not os.path.isdir(parent):
                raise Invalid(f"not a directory: {cwd}")
            break
        next_parent = os.path.dirname(parent)
        if next_parent == parent:
            break
        parent = next_parent
    if not create:
        raise Conflict(f"directory does not exist: {cwd}", code=ConflictCode.DIRECTORY_MISSING)
    try:
        os.makedirs(cwd, exist_ok=True)
    except OSError as exc:
        raise Conflict(f"cannot create directory {cwd}: {exc.strerror or exc}") from exc
    return cwd


def find(config: RuntimeConfig, mode: str | None) -> PermissionMode | None:
    if not mode or mode == AGENTS_OWN:
        return None
    found = next((m for m in config.permission_modes if m.id == mode), None)
    if found is None:
        known = ", ".join(m.id for m in config.permission_modes) or "none"
        raise Invalid(f"{config.name} has no permission mode {mode!r} (it has: {known})")
    return found


def launch_args(config: RuntimeConfig, mode: str | None, defaults: list[str], extra: list[str]) -> list[str]:
    chosen = find(config, mode)
    return [*(chosen.args if chosen else []), *defaults, *extra]


def mode_of(args: list[str] | None, config: RuntimeConfig) -> str | None:
    """The permission mode a session was started in, read back from its arguments."""
    for mode in config.permission_modes:
        n = len(mode.args)
        if any((args or [])[i : i + n] == mode.args for i in range(len(args or []) - n + 1)):
            return mode.id
    return None


def _rank(config: RuntimeConfig, mode: str | None) -> int:
    ids = [m.id for m in config.permission_modes]
    if mode and mode != AGENTS_OWN and mode in ids:
        return ids.index(mode)
    usual = next((i for i, m in enumerate(config.permission_modes) if m.usual), 0)
    return usual


def inherited_mode(
    parent_mode: str | None, parent_config: RuntimeConfig | None, target_config: RuntimeConfig
) -> str | None:
    """The permission mode a parent session passes on to a child running `target_config`: its own mode for the
    same runtime, or `target_config`'s dangerous (bypass) mode when the parent runs in a dangerous mode of
    another runtime."""
    if not parent_mode or parent_config is None:
        return None
    if parent_config.name == target_config.name:
        return parent_mode if any(m.id == parent_mode for m in target_config.permission_modes) else None
    parent = next((m for m in parent_config.permission_modes if m.id == parent_mode), None)
    if parent is not None and parent.dangerous:
        return next((m.id for m in target_config.permission_modes if m.dangerous), None)
    return None


def agent_may_ask(
    config: RuntimeConfig,
    mode: str | None,
    default: str | None,
    may_escalate: bool,
    inherited: str | None = None,
) -> None:
    """Raises Forbidden when an agent asks for more than the owner set up (`agents_may_escalate`) or already
    granted the calling session (`inherited`)."""
    chosen = find(config, mode)
    if chosen is None or may_escalate:
        return
    parent = find(config, inherited)
    if chosen.dangerous:
        if parent is not None and parent.dangerous:
            return
        raise Forbidden(
            f"an agent cannot start a session in {chosen.id} (the owner's to choose: launch.agents_may_escalate)"
        )
    ceiling = max(_rank(config, default), _rank(config, inherited)) if parent is not None else _rank(config, default)
    if _rank(config, mode) > ceiling:
        raise Forbidden(
            f"an agent cannot start a session above the default mode ({default or AGENTS_OWN}) in {chosen.id}"
        )
