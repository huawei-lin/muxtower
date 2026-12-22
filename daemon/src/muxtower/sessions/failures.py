"""The turn that failed last in a session, while nothing came after it: one record, whoever said so (its hook, its
linked server, its transcript, its screen), that stands until evidence of a later turn ends it. Never because time
passed, the input box is back, the agent says it waits for input, or the error left the screen (pure; `live.py`
merges it)."""

import json
import time
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from muxtower.agent_text import truncate
from muxtower.runtimes.errors import ErrorKind, Errors
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import PendingAction

if TYPE_CHECKING:
    from muxtower.hooks.events import HookEvent
    from muxtower.hooks.linked import LinkedEvent
    from muxtower.sessions.live import HookState, ScreenState

# A screen read this long after a turn started shows what came after it: a new prompt would be drawn below the error.
DRAWN_SECONDS = 2.0
ENDS = frozenset({"UserPromptSubmit", "Stop", "SessionStart", "SessionEnd", "Interrupt"})
# At work again; a subagent's says nothing of the main turn.
WORKS = frozenset({"PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionRequest", "PermissionDenied"})


@dataclass(frozen=True)
class FailedTurn:
    kind: ErrorKind
    at: float  # monotonic
    text: str | None = None  # what the agent said of it
    code: str | None = None  # its own code for it
    resets_at: datetime | None = None
    source: str = "hook"  # hook | link | transcript | screen

    def pending(self) -> PendingAction:
        return PendingAction(state=AgentState.ERROR, detail=self.text, resets_at=self.resets_at)

    def dump(self) -> str:
        """JSON for storage; the monotonic time as the clock's, so it survives a restart."""
        at = time.time() - (time.monotonic() - self.at)
        resets = self.resets_at.isoformat() if self.resets_at else None
        data = {"kind": self.kind, "at": at, "text": self.text, "code": self.code, "resets_at": resets}
        return json.dumps({**data, "source": self.source}, ensure_ascii=False)

    @classmethod
    def load(cls, raw: str) -> "FailedTurn | None":
        """None for one that cannot be read (a newer muxtower's kind): what the session shows next says it again."""
        try:
            data = json.loads(raw)
            at = time.monotonic() - max(0.0, time.time() - float(data["at"]))
            resets = datetime.fromisoformat(data["resets_at"]) if data.get("resets_at") else None
            return cls(ErrorKind(data["kind"]), at, data.get("text"), data.get("code"), resets, str(data["source"]))
        except (ValueError, KeyError, TypeError):
            return None


@dataclass(frozen=True)
class TurnMark:
    """The last start or end of a turn a transcript records."""

    at: float | None = None  # epoch seconds, as written; None: not said
    turn_id: str | None = None
    ended: bool = False  # a turn ended; else one started
    failed: bool = False  # it ended in an error
    text: str | None = None
    code: str | None = None


def failed(errors: Errors | None, at: float, text: str | None, code: str | None, source: str) -> FailedTurn:
    said = errors.read(code, text) if errors else None
    text = truncate(text) if text else None
    return FailedTurn(
        said.kind if said else ErrorKind.UNKNOWN, at, text, code, said.resets_at if said else None, source
    )


def after_event(failure: FailedTurn | None, event: "HookEvent", errors: Errors | None, now: float) -> FailedTurn | None:
    name, extra = event.hook_event_name, event.model_extra or {}
    if name == "StopFailure":
        code, details = extra.get("error"), extra.get("error_details")
        text = event.last_assistant_message or event.message or (details if isinstance(details, str) else None)
        return failed(errors, now, text, code if isinstance(code, str) else None, "hook")
    if name in ENDS or (name in WORKS and not extra.get("agent_id")):
        return None
    return failure


def after_linked(
    failure: FailedTurn | None, event: "LinkedEvent | None", errors: Errors | None, now: float
) -> FailedTurn | None:
    """An idle right after an error is the end of the turn that failed, not a turn that went well."""
    if event is None:
        return failure
    if event.kind == "error":
        return failed(errors, now, event.error, None, "link")
    if event.kind == "turn_ended" and not event.last_message and not event.interrupted:
        return failure
    return None


def after_mark(
    failure: FailedTurn | None, mark: TurnMark, hook: "HookState | None", errors: Errors | None, now: float
) -> FailedTurn | None:
    """A mark just read, asked once for each. Times compare, as one machine wrote both: what a hook told of since the
    mark is a later turn, or a later conversation."""
    at = now - max(0.0, time.time() - mark.at) if mark.at is not None else now
    if not mark.failed:
        if mark.ended and failure is not None and failure.source == "screen":
            return failure  # an agent that writes no error into its transcript ends a failed turn like any other
        return None if failure is not None and at > failure.at else failure
    if hook is not None and hook.at > at and hook.state != AgentState.ERROR:
        return failure
    if failure is not None and failure.source not in ("screen", "transcript"):
        return failure  # the agent said so itself, with what it knows
    return failed(errors, at, mark.text, mark.code, "transcript")


def after_screen(
    failure: FailedTurn | None,
    hook: "HookState | None",
    screen: "ScreenState | None",
    errors: Errors | None,
    now: float,
) -> FailedTurn | None:
    """What a screen just read adds: work seen since ends it; an error its rules see as the last thing said is one."""
    if screen is None:
        return failure
    seen = screen.classification
    if seen.state == AgentState.BUSY and seen.rule is not None:
        return None if failure is not None and screen.since > failure.at else failure
    if seen.state != AgentState.ERROR or failure is not None:
        return failure
    if hook is not None and hook.state == AgentState.BUSY and now - hook.at < DRAWN_SECONDS:
        return None  # maybe drawn before the turn that hook told of
    at = max(screen.since, hook.at) if hook is not None else screen.since
    found = failed(errors, at, seen.detail, None, "screen")
    resets = seen.resets_at or found.resets_at
    kind = ErrorKind.USAGE_LIMIT if found.kind == ErrorKind.UNKNOWN and seen.resets_at else found.kind
    return FailedTurn(kind, at, found.text, None, resets, "screen")
