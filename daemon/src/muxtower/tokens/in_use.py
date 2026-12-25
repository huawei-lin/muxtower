"""The model a session works with now, for its card and its header: the newest word of three. What its agent's log says
(`readers.py` `in_use`), which knows a model picked inside the agent (/model) from its next response, or at once where
the agent logs the choice. What its screen shows around the input box (`runtimes/model_shown.py`), at once, but as
people read it: `listed_model` finds which model that is. And what it was started with, which counts only while newer
than the others: just started again with other options (or given others while asleep), nothing answered yet."""

import re
from datetime import UTC, datetime
from functools import lru_cache

from muxtower.tokens.models import ModelInUse
from muxtower.tokens.readers import InUse, split_effort

Shown = tuple[str, datetime]  # what a screen showed, and when it last did
LONG_AGO = datetime.min.replace(tzinfo=UTC)


def _same(chosen: str, seen: str) -> bool:
    """Whether a model chosen by an alias ("opus", "opus[1m]") is the one the log names in full."""
    alias = chosen.partition("[")[0].lower()
    return alias == seen.lower() or alias in re.split(r"[-\s]", seen.lower())


def _letters(name: str) -> str:
    return re.sub(r"[\W_]", "", name.lower())


@lru_cache(maxsize=512)
def listed_model(name: str, effort: str | None, ids: tuple[str, ...], labels: tuple[tuple[str, str], ...]) -> str:
    """The id of the model a screen calls `name` ("Opus 5.6", "Gemini Carbon", "Claude Sonnet 5 Anthropic"): the one of
    that label (`labels`: label, id; one with its effort, "Gemini Carbon (High)", too), else the one of `ids` spelled
    like it ("claude-opus-5-6", "anthropic/claude-sonnet-5"). `name` itself when none is."""
    said = _letters(name)
    if not said or name in ids:
        return name
    for wanted in (said + (effort or ""), said):
        for label, model in labels:
            if _letters(label) == wanted:
                return model
    for model in (*ids, *(model for _, model in labels)):
        plain = re.sub(r"-\d{8}$", "", model.partition("[")[0])
        provider, _, own = plain.rpartition("/")
        if _letters(plain).endswith(said) or (provider and _letters(own + provider) == said):
            return model.partition("[")[0]
    return name


def in_use(
    seen: InUse | None, model: str | None, effort: str | None, chosen_at: datetime | None, effort_in_model: bool,
    model_shown: Shown | None = None, effort_shown: Shown | None = None,
) -> ModelInUse | None:  # fmt: skip
    """`seen`: its log's word; `model`, `effort`: its launch options, in force since `chosen_at` (None: since before
    this daemon started); `model_shown`, `effort_shown`: its screen's ("": no effort). None: none names a model."""
    if model and effort_in_model:
        model, named = split_effort(model)
        effort = effort or named
    at = chosen_at or LONG_AGO
    if seen and seen.effort_at:
        effort_shown = max((seen.effort or "", seen.effort_at), effort_shown or ("", LONG_AGO), key=lambda s: s[1])
        seen = seen if seen.model else None  # an effort alone: the model's it was started with
    found: ModelInUse | None
    if seen is None:
        found = ModelInUse(model=model, effort=effort) if model else None
    elif chosen_at is None or chosen_at <= seen.at:
        found, at = ModelInUse(model=seen.model, effort=seen.effort), seen.at
    elif model and not _same(model, seen.model):
        found = ModelInUse(model=model, effort=effort)
    else:
        found = ModelInUse(model=seen.model, effort=effort or seen.effort)
    if model_shown and model_shown[1] > at:
        name, at = model_shown
        if found is None or not _same(found.model, name):  # another model: the last one's effort is not its own
            found = ModelInUse(model=name, effort=None)
        else:
            found = ModelInUse(model=name, effort=found.effort)
    if found and effort_shown and effort_shown[1] >= at:
        found = ModelInUse(model=found.model, effort=effort_shown[0] or None)
    return found
