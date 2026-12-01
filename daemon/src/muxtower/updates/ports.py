"""Where releases are learned (PyPI, the project's list of important ones) and where what was learned is kept."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol


class ReleasesPort(Protocol):
    """Plain GETs of public JSON, sending nothing about the user; Unavailable when there is no answer."""

    def pypi(self) -> Any: ...

    def important(self) -> Any: ...


@dataclass
class Known:
    """What the hub last learned, and the owner's dismissal; kept across restarts."""

    asked_at: datetime | None = None  # the last attempt, answered or not: at most one a day
    releases: dict[str, datetime] = field(default_factory=dict)  # final version → first upload
    important: dict[str, str] = field(default_factory=dict)  # version → reason
    dismissed_at: datetime | None = None
    dismissed_latest: str | None = None  # the newest release when it was dismissed


class KnownStore(Protocol):
    def load(self) -> Known: ...

    def save(self, known: Known) -> None: ...
