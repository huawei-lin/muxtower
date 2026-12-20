"""The launch keys from before they were kept per runtime (`launch.claude_code_mode`, …: `config.OLD_LAUNCH_KEYS`):
taken as aliases of the new ones when written, kept in step when the new ones are saved (a daemon downgraded, or
an older hub writing to this node, still finds them), and folded into the new ones when read, the one written
last counting (an older daemon may have changed the old key since)."""

from collections.abc import Iterable
from typing import Any

from muxtower.config import OLD_LAUNCH_KEYS
from muxtower.settings.catalog import ARGS_PREFIX

MODE_KEY = "launch.mode"
# Each old key: (the new key it stands for, the runtime it names, "mode" or "args").
OLD_KEYS = {
    f"launch.{old}": (MODE_KEY if part == "mode" else f"{ARGS_PREFIX}{runtime}", runtime, part)
    for runtime, keys in OLD_LAUNCH_KEYS.items()
    for part, old in zip(("mode", "args"), keys, strict=True)
}


def old_keys_for(runtimes: Iterable[str] = ()) -> dict[str, tuple[str, str, str]]:
    """Old per-runtime launch keys (`launch.<runtime>_mode`, `launch.<runtime>_args`), covering both the
    shipped compatibility table (`OLD_LAUNCH_KEYS`) and every runtime installed on this daemon."""
    mapping = dict(OLD_KEYS)
    for runtime in runtimes:
        slug = runtime.replace("-", "_")
        mapping.setdefault(f"launch.{slug}_mode", (MODE_KEY, runtime, "mode"))
        mapping.setdefault(f"launch.{slug}_args", (f"{ARGS_PREFIX}{runtime}", runtime, "args"))
    return mapping


def aliased(values: dict[str, Any], modes_now: dict[str, str], runtimes: Iterable[str] = ()) -> dict[str, Any]:
    """`values` with each old launch key as its new one; where both are given, the new one. `modes_now`: the
    running `launch.mode`, which an old mode key changes one runtime of."""
    keys = old_keys_for(runtimes)
    out: dict[str, Any] = {}
    for key, value in values.items():
        if key not in keys:
            continue
        new, runtime, part = keys[key]
        if part == "args":
            out[new] = value
            continue
        modes = dict(out.get(MODE_KEY) or modes_now)
        if value is None or value == "agent":
            modes.pop(runtime, None)
        else:
            modes[runtime] = value
        out[MODE_KEY] = modes or None
    out.update({key: value for key, value in values.items() if key not in keys})
    return out


def in_step(checked: dict[str, Any], runtimes: Iterable[str] = ()) -> dict[str, Any]:
    """The old keys, kept in step with what is saved."""
    keys = old_keys_for(runtimes)
    old: dict[str, Any] = {}
    for old_key, (new, runtime, part) in keys.items():
        if new in checked:
            value = checked[new]
            old[old_key] = (value or {}).get(runtime) if part == "mode" else value
    return old


def folded(found: dict[str, tuple[Any, str]], runtimes: Iterable[str] = ()) -> dict[str, Any]:
    """What is stored (key: (value, when written)), by key, each old launch key folded into its new one unless
    that one was saved since (or with it, in step)."""
    keys = old_keys_for(runtimes)
    stored = {key: value for key, (value, _) in found.items() if key not in keys}
    for old_key, (new, runtime, part) in keys.items():
        if old_key not in found:
            continue
        value, at = found[old_key]
        if new in found and found[new][1] >= at:
            continue
        if part == "args":
            stored[new] = value
        else:
            stored[new] = {**(stored.get(new) or {}), runtime: value}
    return stored
