"""The turn that failed last in a session, while nothing came after it: one record, whoever said so (its hook, its
linked server, its screen), that stands until evidence of a later turn ends it. Never because time passed, the input
box is back, the agent says it waits for input, or the error left the screen (pure; `live.py` merges it)."""

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from muxtower.agent_text import truncate
from muxtower.runtimes.errors import ErrorKind, Errors
from muxtower.runtimes.models import AgentState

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
    source: str = "hook"  # hook | link | screen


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
