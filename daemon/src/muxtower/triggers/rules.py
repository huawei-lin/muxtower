"""A trigger's rules on one event's payload: a field by its dotted path, a condition on it, its string form."""

import json
from typing import Any

from muxtower.matching import TIMED_OUT, BoundedPattern, Unfinished
from muxtower.triggers.models import Condition

MISSING = object()  # no such field (a missing key, an index past the end, a field of a text payload)


def field(payload: Any, path: str) -> Any:
    """The value at a dotted path: dict keys, list indexes as digits. MISSING when it is not there; a text
    (non-JSON) payload has no fields."""
    if isinstance(payload, str):
        return MISSING
    value = payload
    for part in path.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return MISSING
    return value


def text_of(value: Any) -> str:
    """A value as a condition compares it: a string as it is, anything else as JSON (10, true, null)."""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def holds(condition: Condition, payload: Any) -> bool | Unfinished:
    """Whether it holds. TIMED_OUT (false) when its pattern ran out of time on this payload: the next payload is
    tried as ever, so that one made to time out switches nothing off."""
    value = field(payload, condition.field)
    if value is MISSING:
        return False
    if condition.op == "equals":
        return text_of(value) == condition.value
    if condition.op == "contains":
        if isinstance(value, list):
            return any(text_of(v) == condition.value for v in value)
        return condition.value in text_of(value)
    try:
        found = BoundedPattern(condition.value).search(text_of(value))
    except ValueError:
        return False  # the owner's pattern does not compile: it never holds
    return found if found is TIMED_OUT else found is not None


def why_filtered(conditions: list[Condition], payload: Any) -> str | None:
    """What the trigger's history says of the first condition that does not hold (all must), or None."""
    for c in conditions:
        if not (held := holds(c, payload)):
            slow = " (took too long on this event, taken as not matching)" if held is TIMED_OUT else ""
            return f"filtered: {c.field} {c.op} {c.value}{slow}"
    return None
