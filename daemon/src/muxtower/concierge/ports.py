from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol


@dataclass
class ConciergeState:
    session_id: str | None = None
    watched: list[str] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)  # each watched session's name when it was watched
    # What each watched session was last seen as (state, reply hash) and the conversation item it was told
    # up to, so what happens while the daemon is down is told after it.
    seen: dict[str, list[str]] = field(default_factory=dict)
    cursors: dict[str, int] = field(default_factory=dict)
    # What each was last told of (`sessions/finished.py` Told.dump), beside the two above, which an older version
    # reads as they always were.
    told: dict[str, dict[str, Any]] = field(default_factory=dict)
    # How its session was started (`service.LAUNCH`): one from an earlier way (0: before it was kept) is
    # started again the new way, once (`ConciergeService.ensure`).
    launch: int = 0
    # `LAUNCH` and a hash of what confined it as it started (`concierge/stamp.py`): another one now, or none (a
    # release before stamps), and it is started again, once.
    stamp: str | None = None
    # The device token concierges before `LAUNCH` reached MCP with is revoked, its file removed (`retire_token`).
    token_retired: bool = False
    # The agent's version the owner was last told is not the one its confinement was checked on (once a version).
    version_noticed: str | None = None
    # The name it was started with (its Remote Control title, given only at launch). None: started before this was
    # kept, under the then default unless the owner had set one (`lifecycle.launched_name`).
    name: str | None = None


@dataclass(frozen=True)
class RecordedEvent:
    number: int
    line: str
    delivered: bool


class ConciergeEvents(Protocol):
    """The events told to the concierge, kept on the hub (the latest few hundred), with what is still to tell."""

    def next_number(self) -> int: ...
    def add(self, number: int, at: datetime, session_id: str, line: str) -> int:
        """Stores it; how many events not told yet it dropped to make room (past `KEEP_UNTOLD`)."""
        ...

    def after(self, number: int, limit: int) -> list[RecordedEvent]: ...
    def undelivered(self) -> list[RecordedEvent]: ...
    def mark_delivered(self, up_to: int) -> None: ...


class ConciergeStore(Protocol):
    def load(self) -> ConciergeState: ...
    def save(self, state: ConciergeState) -> None: ...
    def write_private(self, name: str, content: str) -> Path:
        """A file only the owner can read (mode 0600), for the session's instructions."""
        ...

    def remove_private(self, name: str) -> None:
        """That file gone, if it was there."""
        ...
