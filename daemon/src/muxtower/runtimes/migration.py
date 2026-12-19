"""The migration guard: for each overlay file, the runtime it gives compared with what releases before overlays made
of the same file (it replaced the shipped runtime whole, `Shipped` fields aside). Each difference is told by its
code, once per start, so an owner whose copy now reads differently knows why and can add `replace = true`:

- D1 the file lacks a field, table key or rule key the shipped file has: default before, shipped now;
- D2 it lacks a shipped rule, permission mode or usage model: gone before, back now;
- D3 it lacks an entry of a set: gone before, back now;
- D4 it has a rule under a name the shipped file renamed: one rule before, both now;
- D5 a bad rule overriding a shipped name: dropped before, the shipped rule kept now;
- D6 a bad `[submit]`, `[stop]`, `[server]` or `[usage]`: off before, the shipped table kept now;
- D7 a bad label or icon: none before, the shipped one now;
- D8 it reorders an ordered list and lacks entries: those placed next to their shipped neighbours now;
- D10 a value that failed the whole file: the shipped runtime before, only that value dropped now;
- D11 needs_trust in auto_approve_states: auto-approved before, refused now (`replace = true` files too).
D9 (several files naming one runtime) is told where the others are refused (`spec._one_per_name`)."""

import copy
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from importlib import resources
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from muxtower.runtimes.kinds import kind_of, nested_model
from muxtower.runtimes.merging import Report, at
from muxtower.runtimes.spec import Runtime, RuntimeConfig, replaced_runtime

logger = logging.getLogger("muxtower.runtimes")

KEYED = {
    "rules": "name",
    "permission_modes": "id",
    "models": "id",
    "effort_levels": "id",
    "usage.models": "match",
}
QUIET = ("muxtower.runtimes", "muxtower.tokens")
KEEPS_OLD = ("D1", "D2", "D3", "D4", "D5", "D6", "D7", "D8", "D10")  # what `replace = true` keeps as before


@contextmanager
def _quiet() -> Iterator[None]:
    """The other side is computed for comparison only: its logs would repeat the overlay's."""

    def drop(_: logging.LogRecord) -> bool:
        return False

    loggers = [logging.getLogger(name) for name in QUIET]
    for each in loggers:
        each.addFilter(drop)
    try:
        yield
    finally:
        for each in loggers:
            each.removeFilter(drop)


PARTIAL = "partial"  # a file that lacks what a whole runtime needs: written as an overlay, never a copy


def as_before(
    shipped: Runtime, user: dict[str, Any], directory: Path | resources.abc.Traversable, file: str
) -> Runtime | str | None:
    """The runtime releases before overlays made of `file`; None when a value of it failed the whole file (the
    shipped one ran); PARTIAL when it only lacks what a whole runtime needs (`binary`): an overlay, never a copy,
    so there is nothing to migrate."""
    data = copy.deepcopy({k: v for k, v in user.items() if k != "replace"})
    with _quiet():
        try:
            return replaced_runtime(data, directory, file, "user", shipped, today=True)
        except ValidationError as exc:
            return PARTIAL if all(e["type"] == "missing" for e in exc.errors()) else None
        except ValueError:
            return None


def _changed(model: type[BaseModel], a: BaseModel, b: BaseModel, path: str = "") -> list[str]:
    """The paths where `a` and `b` differ: tables walked into, every other field a leaf."""
    out = []
    for name in model.model_fields:
        left, right = getattr(a, name), getattr(b, name)
        if left == right:
            continue
        nested = nested_model(model, name)
        where = f"{path}{name}"
        if (
            kind_of(model, name).kind == "table"
            and nested
            and isinstance(left, BaseModel)
            and isinstance(right, BaseModel)
        ):
            out += _changed(nested, left, right, f"{where}.")
        else:
            out.append(where)
    return out


def _entries(config: RuntimeConfig, path: str) -> list[BaseModel]:
    if path == "usage.models":
        return list(config.usage.models) if config.usage else []
    return list(getattr(config, path))


def _keyed(
    path: str, shipped: RuntimeConfig, user: dict[str, Any], now: RuntimeConfig, before: RuntimeConfig
) -> list[tuple[str, str]]:
    ident = KEYED[path]
    found, given = at(user, path.split("."))
    if not found or not isinstance(given, list):
        return [("D1", path)]
    named = [e.get(ident) for e in given if isinstance(e, dict)]
    shipped_names = [getattr(e, ident) for e in _entries(shipped, path)]
    now_entries = {getattr(e, ident): e for e in _entries(now, path)}
    before_entries = {getattr(e, ident): e for e in _entries(before, path)}
    missing = [n for n in shipped_names if n not in named and n in now_entries and n not in before_entries]
    codes: list[tuple[str, str]] = []
    if missing:
        order = [n for n in named if n in shipped_names]
        if path != "usage.models" and order != [n for n in shipped_names if n in order]:
            codes += [("D8", f"{path}.{n}") for n in missing]
        else:
            codes += [("D4" if _renamed(path, n, now, shipped_names) else "D2", f"{path}.{n}") for n in missing]
    for name, entry in now_entries.items():
        old = before_entries.get(name)
        if old is None or old == entry:
            continue
        mine = next((e for e in given if isinstance(e, dict) and e.get(ident) == name), {})
        model = type(entry)
        for key in model.model_fields:
            if getattr(entry, key) != getattr(old, key):
                codes.append(("D1" if key not in mine else "other", f"{path}.{name}.{key}"))
    return codes


def _renamed(path: str, name: str, now: RuntimeConfig, shipped_names: list[str]) -> bool:
    """D4, told apart from D2: a rule of the file's own sits right next to the shipped one it lacks, in the same
    state, as a rule renamed in its place would."""
    if path != "rules":
        return False
    rules = now.rules
    at = next(i for i, r in enumerate(rules) if r.name == name)
    beside = [rules[i] for i in (at - 1, at + 1) if 0 <= i < len(rules)]
    return any(r.name not in shipped_names and r.state == rules[at].state for r in beside)


def differences(
    shipped: Runtime, user: dict[str, Any], now: Runtime, before: Runtime | str | None, report: Report
) -> list[tuple[str, str]]:
    """Each difference between the overlay (`now`) and what releases before overlays made (`before`), by code."""
    if isinstance(before, str):
        return []
    if before is None:
        return [e for e in report.events if e[0] == "D10"] or [("D10", "the file")]
    codes = [e for e in report.events if e[0] in ("D5", "D6", "D7", "D11")]
    covered = [name for _, name in codes]
    if before.icon != now.icon and not any(name == "icon" for name in covered):
        codes.append(("D7", "icon"))
    for path in _changed(RuntimeConfig, now.config, before.config):
        if any(path == c or path.startswith(f"{c}.") or c.startswith(f"{path}.") for c in covered):
            continue
        if path in KEYED:
            codes += _keyed(path, shipped.config, user, now.config, before.config)
            continue
        parts = path.split(".")
        model: type[BaseModel] = RuntimeConfig
        for part in parts[:-1]:
            model = nested_model(model, part) or model
        kind = kind_of(model, parts[-1]).kind if parts[-1] in model.model_fields else "atomic"
        if kind == "set":
            codes.append(("D3", path))
        elif not at(user, parts)[0]:
            codes.append(("D1", path))
        else:
            codes.append(("other", path))
    return codes


def say(file: str, codes: list[tuple[str, str]]) -> str:
    grouped: dict[str, list[str]] = {}
    for code, name in codes:
        grouped.setdefault(code, []).append(name)
    parts = [f"{code} {', '.join(names)}" for code, names in grouped.items()]
    line = f"{file}: overlay differs from replace: {'; '.join(parts)}"
    if any(code in KEEPS_OLD for code in grouped):
        line += "; add replace = true to keep the old result"
    return line


def log_differences(
    shipped: Runtime,
    user: dict[str, Any],
    now: Runtime,
    report: Report,
    directory: Path | resources.abc.Traversable,
    file: str,
) -> list[tuple[str, str]]:
    """The migration guard's one line for an overlay file, when it reads differently than before."""
    codes = differences(shipped, user, now, as_before(shipped, user, directory, file), report)
    if codes:
        logger.warning(say(file, codes))
    return codes
