"""The model a session works with now, for its card and its header: what its agent's log says (`readers.py`
`in_use`), else what it was started with. The log knows a model picked inside the agent (/model), which its launch
options never say; the options know better only while they are newer than the log's word: just started again with
others (or given others while asleep), nothing answered yet."""

from datetime import datetime

from muxtower.tokens.models import ModelInUse
from muxtower.tokens.readers import InUse, split_effort


def _same(chosen: str, seen: str) -> bool:
    """Whether a model chosen by an alias ("opus", "opus[1m]") is the one the log names in full."""
    alias = chosen.partition("[")[0].lower()
    return alias == seen.lower() or alias in seen.lower().split("-")


def in_use(
    seen: InUse | None, model: str | None, effort: str | None, chosen_at: datetime | None, effort_in_model: bool
) -> ModelInUse | None:
    """`seen`: its log's word; `model`, `effort`: its launch options, in force since `chosen_at` (None: since before
    this daemon started). None: neither names a model."""
    if model and effort_in_model:
        model, named = split_effort(model)
        effort = effort or named
    if seen is None:
        return ModelInUse(model=model, effort=effort) if model else None
    if chosen_at is None or chosen_at <= seen.at:
        return ModelInUse(model=seen.model, effort=seen.effort)
    if model and not _same(model, seen.model):
        return ModelInUse(model=model, effort=effort)
    return ModelInUse(model=seen.model, effort=effort or seen.effort)
