"""The merge of an overlay: the owner's TOML data over the shipped file's, each field by its kind
(`runtimes/kinds.py`); each keyed entry checked as it merges (a bad override keeps the shipped entry, a bad new one
is dropped), the rest checked afterwards (`runtimes/overlay_checks.py`)."""

import copy
import logging
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from muxtower.runtimes.guards import guard_rules, warn_guards
from muxtower.runtimes.kinds import kind_of, nested_model, shipped_only
from muxtower.runtimes.order import Entry, place
from muxtower.runtimes.spec import RuleConfig, Runtime, RuntimeConfig, checked_rule
from muxtower.tokens.spec import ModelUsage

logger = logging.getLogger("muxtower.runtimes")

PLACING = ("disabled", "before", "after")  # a keyed entry's keys that say where it goes, never kept on it


@dataclass
class Report:
    """What an overlay did, for its start line (S3) and the migration guard (`runtimes/migration.py`)."""

    file: str
    origins: dict[str, str] = field(default_factory=dict)  # each rule's: shipped, user, shipped+user
    added: dict[str, str] = field(default_factory=dict)  # a new rule: where it went
    disabled: list[str] = field(default_factory=list)
    fields: list[str] = field(default_factory=list)  # what else it changed: "prompt", "menu.not_choices (+1)"
    # What was dropped and the shipped value kept, by D code: ("D5", "rules.working"), ("D6", "submit").
    events: list[tuple[str, str]] = field(default_factory=list)
    replaced: set[str] = field(default_factory=set)


@dataclass
class Merging:
    file: str
    replaced: set[str]
    report: Report
    shipped_rules: list[RuleConfig]


def _default(model: type[BaseModel], key: str) -> Any:
    value = model.model_fields[key].get_default(call_default_factory=True)
    return value.model_dump(mode="json") if isinstance(value, BaseModel) else copy.deepcopy(value)


def _table(
    model: type[BaseModel], shipped: dict[str, Any], user: dict[str, Any], path: str, m: Merging
) -> dict[str, Any]:
    out = copy.deepcopy(shipped)
    for key, value in user.items():
        where = f"{path}{key}"
        if key in model.model_fields and shipped_only(model, key):
            out[key] = copy.deepcopy(value)  # never used: `pinned_concierge` puts the shipped value back, logged
            continue
        keyed = key in model.model_fields and kind_of(model, key).kind in ("keyed", "ordered")
        if key not in model.model_fields or (where in m.replaced and not keyed):
            out[key] = copy.deepcopy(value)
            if key in model.model_fields and shipped.get(key) != value:
                m.report.fields.append(where)
            continue
        kind = kind_of(model, key)
        current = shipped[key] if key in shipped else _default(model, key)
        if kind.kind == "atomic":
            out[key] = copy.deepcopy(value)
            if current != value:
                m.report.fields.append(where)
        elif kind.kind == "table":
            if not isinstance(value, dict):
                logger.error("ignoring %s in runtime file %s: a table; the shipped one is kept", where, m.file)
                continue
            nested = nested_model(model, key)
            table: dict[str, Any] = current if isinstance(current, dict) else {}
            if nested is None:
                out[key] = {**table, **copy.deepcopy(value)}
                m.report.fields += [f"{where}.{k}" for k, v in value.items() if table.get(k) != v]
            else:
                out[key] = _table(nested, table, value, f"{where}.", m)
        elif kind.kind == "set":
            if not isinstance(value, list):
                logger.error("ignoring %s in runtime file %s: a list; the shipped one is kept", where, m.file)
                continue
            entries: list[Any] = list(current) if isinstance(current, list) else []
            added = [v for i, v in enumerate(value) if v not in entries and v not in value[:i]]
            out[key] = entries + copy.deepcopy(added)
            if added:
                m.report.fields.append(f"{where} (+{len(added)})")
        else:
            if not isinstance(value, list):
                logger.error("ignoring %s in runtime file %s: a list of tables; the shipped one is kept", where, m.file)
                continue
            out[key] = _keyed(model, key, current if isinstance(current, list) else [], value, where, m)
    return out


def _entry_check(where: str) -> Any:
    if where == "rules":
        return checked_rule
    if where == "usage.models":
        return ModelUsage.model_validate
    return None


def _keyed(
    model: type[BaseModel], key: str, shipped: list[Any], user: list[Any], where: str, m: Merging
) -> list[dict[str, Any]]:
    """A keyed list merged per entry: an entry naming a shipped one is merged over it (checked, else the shipped one
    kept), a new one added (checked, else dropped), `disabled = true` drops a shipped one; ordered lists are placed
    by `runtimes/order.py`, others keep shipped order with new entries last."""
    kind = kind_of(model, key)
    ident = kind.key or ""
    entry_model = nested_model(model, key)
    assert entry_model is not None
    check = _entry_check(where) or entry_model.model_validate
    replaced = where in m.replaced
    rules = where == "rules"
    base = {} if replaced else {e[ident]: e for e in shipped if isinstance(e, dict) and isinstance(e.get(ident), str)}
    merged: dict[str, dict[str, Any]] = {}
    entries: list[Entry] = []
    disabled: set[str] = set()
    for i, raw in enumerate(user, 1):
        name = raw.get(ident) if isinstance(raw, dict) else None
        if not isinstance(name, str):
            logger.error("ignoring %s entry %d in runtime file %s: it has no %s", where, i, m.file, ident)
            continue
        if name in merged or name in disabled:
            logger.error("ignoring %s entry %d in runtime file %s: %s is named before", where, i, m.file, name)
            continue
        entry = {k: v for k, v in raw.items() if k not in PLACING}
        placing = {k: raw[k] for k in PLACING if k in raw}
        if replaced and placing:
            logger.error(
                "ignoring %s in %s %s of runtime file %s: replace names %s, so there is nothing to place against",
                ", ".join(placing), where, name, m.file, where,
            )  # fmt: skip
            placing = {}
        anchors: dict[str, str | None] = {"before": None, "after": None}
        for word in ("before", "after"):
            value = placing.get(word)
            if value is not None and (not isinstance(value, str) or kind.kind != "ordered"):
                logger.error("ignoring %s of %s %s in runtime file %s", word, where, name, m.file)
            elif value is not None:
                anchors[word] = value
        off = placing.get("disabled", False)
        if not isinstance(off, bool):
            logger.error("ignoring disabled of %s %s in runtime file %s: true or false", where, name, m.file)
            off = False
        if off:
            if name in base:
                disabled.add(name)
                m.report.disabled.append(name)
            else:
                logger.error(
                    "ignoring disabled %s %s in runtime file %s: no shipped entry has that name", where, name, m.file
                )
            continue
        shipped_entry = base.get(name)
        candidate = {**shipped_entry, **entry} if shipped_entry is not None else entry
        try:
            check(candidate)
        except ValueError:
            if shipped_entry is not None:
                logger.error(
                    "ignoring %s %s in runtime file %s: it does not pass its checks; the shipped one is kept",
                    where, name, m.file,
                )  # fmt: skip
                m.report.events.append(("D5", f"{where}.{name}"))
                candidate = shipped_entry
            else:
                logger.error("ignoring %s %s in runtime file %s: it does not pass its checks", where, name, m.file)
                continue
        merged[name] = copy.deepcopy(candidate)
        entries.append(Entry(name, anchors["before"], anchors["after"]))
        if rules:
            m.report.origins[name] = (
                "user" if shipped_entry is None else "shipped" if candidate == shipped_entry else "shipped+user"
            )
    kept = [name for name in base if name not in disabled]
    for name in kept:
        merged.setdefault(name, copy.deepcopy(base[name]))
        if rules:
            m.report.origins.setdefault(name, "shipped")
    if kind.kind != "ordered":
        order = kept + [e.name for e in entries if e.name not in base]
    else:
        guards = guard_rules(m.shipped_rules) & set(kept) if rules else frozenset()
        placed = place(kept, entries, guards)
        for note in placed.notes:
            logger.info("runtime file %s: %s", m.file, note)
        for name, target in placed.unknown_anchors:
            logger.error("ignoring the anchor of %s %s in runtime file %s: no entry %s", where, name, m.file, target)
        order = placed.order
        if rules:
            m.report.added = {e.name: placed.where.get(e.name, "") for e in entries if e.name not in base}
            warn_guards(m.file, m.shipped_rules, order, merged, base, disabled)
    return [merged[name] for name in order]


def merge(
    shipped: Runtime, shipped_data: dict[str, Any], user: dict[str, Any], file: str, replaced: set[str]
) -> tuple[dict[str, Any], Report]:
    """The owner's `user` data merged over `shipped_data`, each keyed entry checked; nothing else checked yet."""
    report = Report(file, replaced=replaced)
    m = Merging(file, replaced, report, shipped.config.rules)
    merged = _table(RuntimeConfig, shipped_data, {k: v for k, v in user.items() if k != "replace"}, "", m)
    for path in sorted(replaced):
        if not at(user, path.split("."))[0]:
            logger.error("runtime file %s: replace names %s but the file gives none: it is empty", file, path)
            put(merged, path.split("."), False, None)
    return merged, report


def at(data: Any, path: list[str]) -> tuple[bool, Any]:
    for part in path:
        if not isinstance(data, dict) or part not in data:
            return False, None
        data = data[part]
    return True, data


def put(data: dict[str, Any], path: list[str], found: bool, value: Any) -> None:
    """Set `path` in `data` to `value` (a copy), or remove it when not `found`."""
    for part in path[:-1]:
        if not isinstance(data.get(part), dict):
            if not found:
                return  # nothing there to remove
            data[part] = {}
        data = data[part]
    if found:
        data[path[-1]] = copy.deepcopy(value)
    else:
        data.pop(path[-1], None)
