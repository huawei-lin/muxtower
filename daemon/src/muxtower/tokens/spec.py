"""`[usage]` in a runtime's TOML: how its sessions' token usage is read. Data only: the reader is a format of
`readers.py` USAGE_READERS, the windows and prices are per model, and the auto-compact window, where the agent
keeps one, is read from its own settings files (`compact.py`). A bad entry is dropped, logged: a bad model entry
alone, a bad `[usage.compact]` alone (the model windows then serve), an unknown reader the whole table (its
sessions then show no usage)."""

import logging
from typing import Annotated, Any

from pydantic import BaseModel, Field, ValidationError, field_validator

from muxtower.runtimes.kinds import ATOMIC, MERGE_KEYED, MERGE_TABLE
from muxtower.tokens.readers import USAGE_READERS

logger = logging.getLogger("muxtower.tokens")

SETTINGS_FORMATS = ("json", "toml")
PLACES = ("{home}/", "{cwd}/")  # where a settings file may be: the agent's home (its account's), the session's folder


class ModelUsage(BaseModel):
    """One model, or a family (`match`: its id, or how its id starts; `exact`: its id only, so a model not listed is
    never given a listed one's numbers). Prices are USD per million tokens, the provider's list prices for its API:
    an estimate of what the tokens would cost there, never a bill."""

    match: str = Field(min_length=1)
    exact: bool = False
    context_window: int | None = Field(default=None, ge=1000)
    # What the agent's "auto" auto-compact window comes to for this model, where it is known; else the window.
    auto_compact: int | None = Field(default=None, ge=1000)
    input: float | None = Field(default=None, ge=0)
    cache_read: float | None = Field(default=None, ge=0)
    cache_write: float | None = Field(default=None, ge=0)
    output: float | None = Field(default=None, ge=0)

    @property
    def priced(self) -> bool:
        return None not in (self.input, self.cache_read, self.cache_write, self.output)


class CompactSetting(BaseModel):
    """Where the agent keeps the auto-compact window its owner set, read-only. `files` are tried in order, a later
    one winning (`{home}`: the agent's home, its account's when it runs as one; `{cwd}`: the session's folder).
    `model_key`'s `*` is a key naming the model (its id, or how it starts; a trailing `[…]` ignored); it wins over
    `key` within one file. A number of at least `min_tokens` is the window; anything else (`"auto"`) is not."""

    format: str
    files: Annotated[list[str], ATOMIC] = Field(min_length=1)
    key: str | None = None
    model_key: str | None = None
    min_tokens: int = Field(default=0, ge=0)

    @field_validator("format")
    @classmethod
    def known_format(cls, value: str) -> str:
        if value not in SETTINGS_FORMATS:
            raise ValueError(f"format: one of {', '.join(SETTINGS_FORMATS)}")
        return value

    @field_validator("files")
    @classmethod
    def placed(cls, files: list[str]) -> list[str]:
        for file in files:
            if not file.startswith(PLACES) or ".." in file.split("/"):
                raise ValueError("files: each under {home}/ or {cwd}/, without ..")
        return files


class UsageConfig(BaseModel):
    reader: str  # a format of USAGE_READERS
    context_window: int | None = Field(default=None, ge=1000)  # for a model no entry names, unless its log says
    compact: Annotated[CompactSetting | None, MERGE_TABLE] = None
    # Writing its prompt cache costs more than plain input (Claude's): advice on when to compact or start fresh is
    # worth giving. Without it the cache's state is shown where its log says it, without advice.
    cache_write_premium: bool = False
    models: Annotated[list[ModelUsage], MERGE_KEYED("match")] = Field(default_factory=list)

    def model(self, model_id: str | None) -> ModelUsage | None:
        """The entry for `model_id`: the longest `match` it equals or starts with."""
        if not model_id:
            return None
        found = [m for m in self.models if model_id == m.match or (not m.exact and model_id.startswith(m.match))]
        return max(found, key=lambda m: len(m.match), default=None)


def checked_usage(table: Any, file: str) -> dict[str, Any] | None:
    """`[usage]` as the runtime keeps it: its bad model entries and a bad `[usage.compact]` dropped, logged; None
    (no usage shown) for a table that is not one, or names no known reader."""
    if not isinstance(table, dict):
        logger.error("ignoring [usage] in runtime file %s: not a table", file)
        return None
    data = dict(table)
    if data.get("reader") not in USAGE_READERS:
        logger.error("ignoring [usage] in runtime file %s: reader must be one of %s", file, ", ".join(USAGE_READERS))
        return None
    models = data.get("models", [])
    kept = []
    for i, entry in enumerate(models if isinstance(models, list) else [], 1):
        try:
            kept.append(ModelUsage.model_validate(entry).model_dump())
        except ValidationError:
            logger.error("ignoring [[usage.models]] entry %d in runtime file %s", i, file)
    data["models"] = kept
    if "compact" in data:
        try:
            CompactSetting.model_validate(data["compact"])
        except ValidationError:
            logger.error("ignoring [usage.compact] in runtime file %s: the model windows serve", file)
            data["compact"] = None
    try:
        UsageConfig.model_validate(data)
    except ValidationError:
        logger.error("ignoring [usage] in runtime file %s", file)
        return None
    return data
