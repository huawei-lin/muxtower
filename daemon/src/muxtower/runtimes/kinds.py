"""How an owner's runtime file merges into the shipped one (`runtimes/overlay.py`): each field of a runtime's
models says its merge kind, with an `Annotated` marker next to it.

- no marker: atomic, for a scalar (the owner's value wins whole);
- `ATOMIC`: atomic, said for a list or a table whose order or parts are one meaning (an argv, key steps, patterns
  tried in order);
- `MERGE_TABLE`: merged key by key, each by its own kind (a model), or each key atomic (a `dict`);
- `MERGE_SET`: a list whose order is free (membership, any of, all of): the union, shipped entries first;
- `MERGE_KEYED(key)`: a list of tables with an identity key, order free: merged per entry, new ones appended;
- `MERGE_ORDERED_KEYED(key)`: the same where order is meaning, placed by `runtimes/order.py`;
- `SHIPPED_ONLY`: never the owner's, always the shipped file's (what confines the concierge).

`fields_without_kind` walks every nested model and says what lacks a kind or has one that does not fit (a test
runs it), so a new list or table cannot slip in with an accidental merge."""

import types
from dataclasses import dataclass
from typing import Annotated, Union, get_args, get_origin

from pydantic import BaseModel


@dataclass(frozen=True)
class Merge:
    kind: str  # "atomic", "table", "set", "keyed", "ordered"
    key: str | None = None  # a keyed list's identity key


ATOMIC = Merge("atomic")
MERGE_TABLE = Merge("table")
MERGE_SET = Merge("set")


def MERGE_KEYED(key: str) -> Merge:  # noqa: N802 - a marker, written like the others
    return Merge("keyed", key)


def MERGE_ORDERED_KEYED(key: str) -> Merge:  # noqa: N802 - a marker, written like the others
    return Merge("ordered", key)


@dataclass(frozen=True)
class ShippedOnly:
    """A field a runtime file never sets for a shipped runtime: the shipped file's value is used, whatever the
    owner's file says (overlay or `replace`), the owner's logged. For what keeps the concierge confined."""


SHIPPED_ONLY = ShippedOnly()


def kind_of(model: type[BaseModel], name: str) -> Merge:
    """The merge kind of `model`'s field `name` (atomic when it has no marker)."""
    info = model.model_fields[name]
    return next((m for m in info.metadata if isinstance(m, Merge)), ATOMIC)


def shipped_only(model: type[BaseModel], name: str) -> bool:
    return SHIPPED_ONLY in model.model_fields[name].metadata


def _unwrap(annotation: object) -> list[object]:
    """The types an annotation may hold: Optional, Union and Annotated taken apart, None left out."""
    origin = get_origin(annotation)
    if origin is Annotated:
        return _unwrap(get_args(annotation)[0])
    if origin is Union or origin is types.UnionType:
        return [t for arg in get_args(annotation) for t in _unwrap(arg)]
    return [] if annotation is type(None) else [annotation]


def _is_model(tp: object) -> bool:
    return isinstance(tp, type) and issubclass(tp, BaseModel)


def nested_model(model: type[BaseModel], name: str) -> type[BaseModel] | None:
    """The model a table field holds, or a keyed list's entries are; None for any other field."""
    for tp in _unwrap(model.model_fields[name].annotation):
        if _is_model(tp):
            return tp  # type: ignore[return-value]
        if get_origin(tp) in (list, tuple, set):
            inner = [t for arg in get_args(tp) for t in _unwrap(arg)]
            if inner and _is_model(inner[0]):
                return inner[0]  # type: ignore[return-value]
    return None


def fields_without_kind(model: type[BaseModel], seen: set[type[BaseModel]] | None = None) -> list[str]:
    """Every field of `model` and the models nested in it whose kind is missing or does not fit its type:
    `Model.field: why`."""
    seen = set() if seen is None else seen
    if model in seen:
        return []
    seen.add(model)
    problems = []
    for name, info in model.model_fields.items():
        where = f"{model.__name__}.{name}"
        kind = kind_of(model, name)
        declared = any(isinstance(m, Merge) for m in info.metadata)
        held = _unwrap(info.annotation)
        origins = {get_origin(t) for t in held}
        listy = origins & {list, tuple, set}
        tabley = dict in origins
        nested = nested_model(model, name)
        if (listy or tabley or nested) and not declared:
            problems.append(f"{where}: a list, table or model with no merge kind")
        elif kind.kind in ("set", "keyed", "ordered") and not listy:
            problems.append(f"{where}: {kind.kind} on a field that is no list")
        elif kind.kind in ("keyed", "ordered") and (nested is None or kind.key not in nested.model_fields):
            problems.append(f"{where}: keyed by {kind.key!r}, which its entries do not have")
        elif kind.kind == "set" and nested is not None:
            problems.append(f"{where}: a set of tables (give it a key)")
        elif kind.kind == "table" and not (tabley or (nested is not None and not listy)):
            problems.append(f"{where}: table on a field that is no table")
        if nested is not None:
            problems += fields_without_kind(nested, seen)
    return problems
