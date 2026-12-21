"""How a session is started: in the permission mode asked for (else the configured default, else the
agent's own settings: nothing added), with the configured default arguments, any explicit model and
effort choices, then extra arguments.

An agent starting a session (MCP `start_session`) may ask for a mode only up to the configured default
(or the agent's usual one), and never a dangerous one (no asking, or no sandbox) unless the owner allowed
it (`launch.agents_may_escalate`): otherwise an agent kept to asking could start one that is not."""

import os
from collections.abc import Sequence

from muxtower.errors import Conflict, ConflictCode, Forbidden, Invalid
from muxtower.runtimes.spec import PermissionMode, RuntimeConfig

AGENTS_OWN = "agent"  # no flag: the agent's own settings decide
_CONFIG_FLAGS = ("-c", "--config")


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


def normalize_model(config: RuntimeConfig, model: str | None, *, headless: bool = False) -> str | None:
    """Validates and normalizes `model`. Returns None when omitted, '' for agent default, or the trimmed id."""
    if model is None:
        return None
    cleaned = model.strip()
    if not cleaned or cleaned == AGENTS_OWN:
        return ""
    if cleaned.startswith("-") or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise Invalid(f"invalid model {model!r}")
    if not headless and not config.model_args:
        raise Invalid(f"{config.name} does not accept a model option")
    return cleaned


def normalize_effort(config: RuntimeConfig, effort: str | None, *, headless: bool = False) -> str | None:
    """Validates and normalizes `effort`. Returns None when omitted, '' for agent default, or a known level id."""
    if effort is None:
        return None
    cleaned = effort.strip()
    if not cleaned or cleaned == AGENTS_OWN:
        return ""
    if not config.effort_levels or (not headless and not config.effort_args):
        raise Invalid(f"{config.name} does not accept an effort level")
    known = [level.id for level in config.effort_levels]
    if cleaned not in known:
        raise Invalid(f"{config.name} has no effort level {cleaned!r} (it has: {', '.join(known)})")
    return cleaned


def _matches_option(args: Sequence[str], index: int, options: Sequence[str]) -> int:
    """Returns how many tokens starting at `index` match any option in `options` (0 when none match)."""
    token = args[index]
    for opt in options:
        if opt.startswith("-"):
            if token == opt:
                return 2 if index + 1 < len(args) else 1
            if token.startswith(f"{opt}="):
                return 1
        else:
            if token in _CONFIG_FLAGS and index + 1 < len(args):
                if args[index + 1].split("=", 1)[0].strip() == opt:
                    return 2
            for flag in _CONFIG_FLAGS:
                if token.startswith(f"{flag}=") and token.split("=", 1)[1].split("=", 1)[0].strip() == opt:
                    return 1
    return 0


def has_option(args: Sequence[str], options: Sequence[str]) -> bool:
    if not options:
        return False
    i = 0
    while i < len(args):
        span = _matches_option(args, i, options)
        if span:
            return True
        i += 1
    return False


def strip_option(args: Sequence[str], options: Sequence[str]) -> list[str]:
    if not options:
        return list(args)
    out: list[str] = []
    i = 0
    while i < len(args):
        span = _matches_option(args, i, options)
        if span:
            i += span
        else:
            out.append(args[i])
            i += 1
    return out


def launch_args(
    config: RuntimeConfig,
    mode: str | None,
    defaults: list[str],
    extra: list[str],
    *,
    model: str | None = None,
    effort: str | None = None,
) -> list[str]:
    chosen = find(config, mode)
    chosen_model = normalize_model(config, model)
    chosen_effort = normalize_effort(config, effort)

    cleaned_defaults = list(defaults)
    model_flags: list[str] = []
    if chosen_model and not has_option(extra, config.model_options):
        cleaned_defaults = strip_option(cleaned_defaults, config.model_options)
        model_flags = [part.replace("{model}", chosen_model) for part in config.model_args]

    effort_flags: list[str] = []
    if chosen_effort and not has_option(extra, config.effort_options):
        cleaned_defaults = strip_option(cleaned_defaults, config.effort_options)
        effort_flags = [part.replace("{effort}", chosen_effort) for part in config.effort_args]

    return [*(chosen.args if chosen else []), *cleaned_defaults, *model_flags, *effort_flags, *extra]


def mode_of(args: list[str] | None, config: RuntimeConfig) -> str | None:
    """The permission mode a session was started in, read back from its arguments (longest match first so a
    multi-flag mode wins over any shorter mode whose flags are a subset, even if an overlay reorders them)."""
    tokens = args or []
    for mode in sorted(config.permission_modes, key=lambda m: len(m.args), reverse=True):
        n = len(mode.args)
        if n and any(tokens[i : i + n] == mode.args for i in range(len(tokens) - n + 1)):
            return mode.id
    return None


def strip_permission_modes(args: Sequence[str], config: RuntimeConfig) -> list[str]:
    """Removes any permission-mode flag sequences from `args` (longest match first)."""
    tokens = list(args)
    for mode in sorted(config.permission_modes, key=lambda m: len(m.args), reverse=True):
        seq = mode.args
        n = len(seq)
        if not n:
            continue
        out: list[str] = []
        i = 0
        while i < len(tokens):
            if tokens[i : i + n] == seq:
                i += n
            else:
                out.append(tokens[i])
                i += 1
        tokens = out
    return tokens


def option_value_of(args: Sequence[str] | None, options: Sequence[str]) -> str | None:
    """Reads back the last explicit value given for any flag or `-c key=val` entry in `options`."""
    if not args or not options:
        return None
    found: str | None = None
    i = 0
    while i < len(args):
        token = args[i]
        matched = 0
        for opt in options:
            if opt.startswith("-"):
                if token == opt and i + 1 < len(args):
                    found, matched = args[i + 1], 2
                    break
                if token.startswith(f"{opt}="):
                    found, matched = token.split("=", 1)[1], 1
                    break
            else:
                if token in _CONFIG_FLAGS and i + 1 < len(args):
                    key, sep, val = args[i + 1].partition("=")
                    if sep and key.strip() == opt:
                        found, matched = val.strip().strip('"').strip("'"), 2
                        break
                for flag in _CONFIG_FLAGS:
                    if token.startswith(f"{flag}="):
                        key, sep, val = token.split("=", 1)[1].partition("=")
                        if sep and key.strip() == opt:
                            found, matched = val.strip().strip('"').strip("'"), 1
                            break
                if matched:
                    break
        i += matched or 1
    return found or None


def model_of(args: Sequence[str] | None, config: RuntimeConfig) -> str | None:
    """The explicit model a session was started with, read back from its stored launch arguments."""
    return option_value_of(args, config.model_options)


def effort_of(args: Sequence[str] | None, config: RuntimeConfig) -> str | None:
    """The explicit reasoning effort a session was started with, read back from its stored launch arguments."""
    return option_value_of(args, config.effort_options)


def extra_args_of(args: Sequence[str] | None, config: RuntimeConfig) -> list[str]:
    """Remaining extra CLI arguments after stripping permission mode, model, and effort options."""
    cleaned = strip_permission_modes(args or [], config)
    cleaned = strip_option(cleaned, config.model_options)
    cleaned = strip_option(cleaned, config.effort_options)
    return cleaned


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
