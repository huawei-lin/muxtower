"""What a linked server (`sources/linked.py`) says about its pane's session, in words of muxtower's own: no
agent's event names. Each protocol translates its events into these (OpenCode: `sources/opencode/state.py`), and
`apply_linked` turns them into the same `HookState` a hook makes, so what follows (persistence, pushes, turns,
unread marks, attention) works as it does for hooks. While its link is up the state is the session's
(`sessions/live.py`: a live link is authoritative); None withdraws it, and the screen rules apply again."""

import time
from dataclasses import dataclass, field
from enum import StrEnum

from muxtower.agent_text import truncate
from muxtower.runtimes.models import AgentState, Option, PendingQuestion
from muxtower.sessions.live import HookState


class LinkedKind(StrEnum):
    TURN_STARTED = "turn_started"
    TURN_ENDED = "turn_ended"
    PERMISSION_ASKED = "permission_asked"
    QUESTION_ASKED = "question_asked"
    ANSWERED = "answered"  # a request was answered (here or at the agent's own screen): it works on
    ERROR = "error"


@dataclass(frozen=True)
class LinkedEvent:
    kind: LinkedKind
    last_message: str | None = None  # TURN_ENDED: its reply, when one is known
    interrupted: bool = False  # TURN_ENDED: the owner stopped the turn; no "finished"
    request_id: str | None = None  # *_ASKED, ANSWERED: the request's own id on the server
    tool_name: str | None = None  # PERMISSION_ASKED
    options: list[Option] = field(default_factory=list)  # PERMISSION_ASKED: how it may be answered
    detail: str | None = None  # PERMISSION_ASKED: what it asks to do; TURN_STARTED: e.g. "retrying (attempt 2)"
    questions: list[PendingQuestion] = field(default_factory=list)  # QUESTION_ASKED
    error: str | None = None  # ERROR: the error's name and message, nothing else


def apply_linked(previous: HookState | None, event: LinkedEvent | None) -> HookState | None:
    """The session's next state after `event`; None (the link is down) withdraws it."""
    if event is None:
        return None
    now = time.monotonic()
    last_message = previous.last_message if previous else None
    replied_at = previous.replied_at if previous else None
    kind = event.kind

    def state(s: AgentState, tool: str | None = None, detail: str | None = None) -> HookState:
        return HookState(state=s, at=now, tool_name=tool, detail=detail, last_message=last_message,
                         replied_at=replied_at)  # fmt: skip

    if kind == LinkedKind.TURN_ENDED:
        if event.last_message and not event.interrupted:
            last_message, replied_at = truncate(event.last_message), time.time()
        ended = state(AgentState.IDLE)
        ended.interrupted = event.interrupted
        return ended
    if kind == LinkedKind.PERMISSION_ASKED:
        asked = state(AgentState.NEEDS_PERMISSION, event.tool_name, event.detail)
        asked.options, asked.request_id = list(event.options), event.request_id
        return asked
    if kind == LinkedKind.QUESTION_ASKED:
        asked = state(AgentState.NEEDS_ANSWER)
        asked.questions, asked.request_id = list(event.questions), event.request_id
        return asked
    if kind == LinkedKind.ERROR:
        return state(AgentState.ERROR, detail=event.error)
    # TURN_STARTED, ANSWERED: it works
    return state(AgentState.BUSY, detail=event.detail if kind == LinkedKind.TURN_STARTED else None)
