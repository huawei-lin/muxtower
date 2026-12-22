"""What kind of failure ended a turn, as its runtime's `[errors]` reads it: by the agent's own code for it, else by the
failure's own text. Never by the screen around it, so no layout is involved. A code no table names is `UNKNOWN`, with
the agent's text: said, never dropped."""

import logging
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from muxtower.matching import TIMED_OUT
from muxtower.runtimes.kinds import ATOMIC, MERGE_KEYED, MERGE_TABLE
from muxtower.runtimes.patterns import MULTILINE, ScreenPattern
from muxtower.runtimes.resets import reset_time, usable_formats

logger = logging.getLogger("muxtower.runtimes")


class ErrorKind(StrEnum):
    LOGIN_REQUIRED = "login_required"  # signed out: someone signs in there
    SUBSCRIPTION = "subscription"  # its plan or account does not allow it
    USAGE_LIMIT = "usage_limit"  # used up until it resets
    RATE_LIMITED = "rate_limited"  # too fast: passes by itself
    CONNECTION = "connection"  # the network, or the agent's service down or overloaded
    UNKNOWN = "unknown"


# What only a person ends: no time passing makes the next turn work.
OWNERS = frozenset({ErrorKind.LOGIN_REQUIRED, ErrorKind.SUBSCRIPTION})


# Said of a session, for agents.
SAID = {
    ErrorKind.LOGIN_REQUIRED: "it is signed out",
    ErrorKind.SUBSCRIPTION: "its plan does not allow this",
    ErrorKind.USAGE_LIMIT: "its usage limit is reached",
    ErrorKind.RATE_LIMITED: "it is rate limited",
    ErrorKind.CONNECTION: "a connection problem",
    ErrorKind.UNKNOWN: "an error",
}


class ErrorText(BaseModel):
    """A failure known by its words, where it comes with no code or with one that says less."""

    name: str
    kind: ErrorKind
    pattern: str
    refines: ErrorKind | None = None  # a code's kind these words say more of ("rate_limit" for a plan's limit too)
    resets: str | None = None  # when it lifts: group "at" (or the first), read by `resets_formats` (`resets.py`)
    resets_formats: Annotated[list[str], ATOMIC] = Field(default_factory=list)

    @model_validator(mode="after")
    def _compiles(self) -> "ErrorText":
        for pattern in (self.pattern, self.resets):
            if pattern is not None:
                ScreenPattern(f"errors.text {self.name}", pattern, MULTILINE)
        self.resets_formats = usable_formats(self.resets_formats, f"errors.text {self.name}")
        return self


class ErrorsConfig(BaseModel):
    codes: Annotated[dict[str, list[str]], MERGE_TABLE] = Field(default_factory=dict)  # kind → the agent's codes
    text: Annotated[list[ErrorText], MERGE_KEYED("name")] = Field(default_factory=list)

    @field_validator("codes")
    @classmethod
    def _known_kinds(cls, codes: dict[str, list[str]]) -> dict[str, list[str]]:
        for kind in [k for k in codes if k not in set(ErrorKind)]:
            logger.error("ignoring errors.codes.%s: no such kind of error", kind)
            del codes[kind]
        return codes

    @field_validator("text", mode="before")
    @classmethod
    def _usable(cls, entries: Any) -> Any:
        """A bad entry goes alone, logged: never the runtime's file."""
        if not isinstance(entries, list):
            return entries
        kept = []
        for entry in entries:
            try:
                kept.append(ErrorText.model_validate(entry))
            except ValidationError as exc:
                name = entry.get("name") if isinstance(entry, dict) else None
                logger.error("ignoring an errors.text entry (%s): %s", name or "no name", exc.errors()[0]["msg"])
        return kept


@dataclass(frozen=True)
class ErrorSaid:
    kind: ErrorKind
    resets_at: datetime | None = None


class Errors:
    def __init__(self, runtime: str, config: ErrorsConfig) -> None:
        self.kinds = {code: ErrorKind(kind) for kind, codes in config.codes.items() for code in codes}
        self.texts = config.text

        def one(entry: ErrorText, field: str, pattern: str) -> ScreenPattern:
            return ScreenPattern(f"{runtime}: errors.text {entry.name} {field}", pattern, MULTILINE)

        self.patterns = {t.name: one(t, "pattern", t.pattern) for t in config.text}
        self.resets = {t.name: one(t, "resets", t.resets) for t in config.text if t.resets and t.resets_formats}

    def read(self, code: str | None, text: str | None, now: datetime | None = None) -> ErrorSaid:
        """`now` (aware; None: the clock) places a reset time the text gives."""
        known = self.kinds.get(code) if code else None
        for entry in self.texts if text else ():
            if known not in (None, entry.kind, entry.refines):
                continue
            if (found := self.patterns[entry.name].search(text or "")) is None or found is TIMED_OUT:
                continue
            return ErrorSaid(entry.kind, self._resets_at(entry, text or "", now))
        return ErrorSaid(known or ErrorKind.UNKNOWN)

    def _resets_at(self, entry: ErrorText, text: str, now: datetime | None) -> datetime | None:
        found = self.resets[entry.name].search(text) if entry.name in self.resets else None
        if found is None or found is TIMED_OUT:
            return None
        said = found.groupdict().get("at") or (found.group(1) if found.re.groups else found.group())
        zone = now.tzinfo if now is not None else None  # None: this machine's local time
        return reset_time(said or "", entry.resets_formats, now or datetime.now().astimezone(), zone)
