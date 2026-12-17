"""The owner's held messages (`SessionDirectory.send_or_hold`), as kept: each session's in their order, with what
else they carry. The directory holds them in memory and writes a session's whole state here after each change, and
reads them all back at start, before anything sends (`load_held`)."""

from collections.abc import Hashable
from dataclasses import dataclass, field
from typing import Protocol

from muxtower.sessions.models import UnsentInput
from muxtower.terminal.models import SendInput


@dataclass
class HeldInput:
    body: SendInput
    deliver_after: bool  # goes in by itself once the dialog is gone; False: waits for the owner


@dataclass
class HeldState:
    """One session's held input. Empty: nothing kept for it."""

    items: list[tuple[str, HeldInput]] = field(default_factory=list)
    login: bool = False  # held during a login: let go, with a notice, once it ends (never typed into it)
    login_notice: str | None = None
    unsent: tuple[UnsentInput, SendInput] | None = None  # a linked pane's, its send tried and failed

    @property
    def empty(self) -> bool:
        return not self.items and not self.login and self.login_notice is None and self.unsent is None


def held_mark(state: HeldState) -> Hashable:
    """What tells one kept state from another without comparing the messages themselves: a message keeps its id
    for as long as it is held, its body unchanged."""
    unsent = state.unsent[0].id if state.unsent else None
    return (tuple((key, item.deliver_after) for key, item in state.items), state.login, state.login_notice, unsent)


class HeldInputStore(Protocol):
    def load(self) -> dict[str, HeldState]: ...

    def save(self, session_id: str, state: HeldState) -> None:
        """Replaces what is kept of the session (empty: deletes it)."""
