"""The model an agent works with now, and its effort, as its own screen says it around its input box: a status line, or
the notice of a change just made there. Its log says them too, but only with its next response, or never (Claude Code's
model shortcut), and some have no log before their first turn. What the names stand for is worked out in
`tokens/in_use.py`."""

from dataclasses import dataclass
from typing import Annotated, NamedTuple

from pydantic import BaseModel, Field, field_validator

from muxtower.matching import BoundedPattern
from muxtower.runtimes.kinds import ATOMIC
from muxtower.runtimes.patterns import MULTILINE, ScreenPattern


class ModelShownConfig(BaseModel):
    """Patterns with a `model` group, an `effort` group, or both. One with both that matches without an effort says
    the model has none; an effort "default" does not say which. A name cut short ("…") must not match."""

    below: Annotated[list[str], ATOMIC] = Field(default_factory=list)  # each line under the box, the lowest first
    # The text above the box, whole (`\Z`: up to the box), as many lines of it, empty ones left out: a fresh screen's
    # text is at its top, the box at its bottom.
    above: Annotated[list[str], ATOMIC] = Field(default_factory=list)
    above_lines: int = Field(default=12, ge=1)
    # A line above the box that says a change its log has too, with when: the log is then read at once.
    logged: str | None = None

    @field_validator("below", "above")
    @classmethod
    def names_something(cls, patterns: list[str]) -> list[str]:
        for pattern in patterns:
            if not BoundedPattern(pattern).compiled.groupindex.keys() & {"model", "effort"}:
                raise ValueError(f"no `model` or `effort` group: {pattern}")
        return patterns


class ModelShown(NamedTuple):
    model: str | None = None  # as the screen names it
    effort: str | None = None  # "": it has none; None: not said
    logged: str | None = None


@dataclass
class ModelReader:
    below: list[ScreenPattern]
    above: list[ScreenPattern]
    above_lines: int
    logged: ScreenPattern | None

    @classmethod
    def of(cls, runtime: str, config: ModelShownConfig) -> "ModelReader":
        def each(field: str, patterns: list[str]) -> list[ScreenPattern]:
            return [ScreenPattern(f"{runtime}: model_shown.{field}[{i}]", p, MULTILINE) for i, p in enumerate(patterns)]

        logged = ScreenPattern(f"{runtime}: model_shown.logged", config.logged) if config.logged else None
        return cls(each("below", config.below), each("above", config.above), config.above_lines, logged)

    def read(self, above: list[str], below: list[str]) -> ModelShown:
        """`above`, `below`: the screen's lines on each side of the input box."""
        above = [line for line in above if line.strip()][-self.above_lines :]
        model = effort = None
        texts = [(p, "\n".join(above)) for p in self.above] + [
            (p, line) for line in reversed(below) for p in self.below
        ]
        for pattern, text in texts:
            if not (match := pattern.search(text)):
                continue
            said = match.groupdict()
            if "model" in said:
                if model is not None or not said["model"]:
                    continue
                model = " ".join(said["model"].split())
            if effort is None and "effort" in said and said["effort"] != "default":
                effort = said["effort"] or ""
        logged = None
        if self.logged:
            logged = next((line.strip() for line in reversed(above) if self.logged.search(line)), None)
        return ModelShown(model, effort, logged)
