"""How a session's last turn ended, read from a conversation that records turn ends (Remote Control's log: its
`result` events), and what that says of a session the hooks still call working (pure; no I/O).

Claude Code may end a turn with no Stop hook (a message over Remote Control that ended at once, in an error):
a "working" the hooks set stays until the screen shows otherwise. The log's `result` after the owner's last message
says the turn is over. Only a "working" the hooks alone give (`StateSource.HOOK`: no spinner on the screen)
gives way: a screen at work is believed over the log, which lags its polls. A turn that ended with no reply
to that message (nothing at all, or an error with no text) is `unanswered`: shown with Retry, never announced as
finished. A message that asked the model nothing (a local command: `/compact`, `/clear`, `/model`; the builder says
which, `local`) ends with no reply by design: never unanswered."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass

from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import (
    ConversationItem,
    ConversationItemKind,
    ItemStatus,
    Session,
    StateSource,
    UnansweredPrompt,
)

Kind = ConversationItemKind
REPLIES = frozenset({Kind.REPLY, Kind.NEXT_STEP, Kind.SHARED})
WORK = frozenset({Kind.REPLY, Kind.TOOL, Kind.APPROVAL, Kind.QUESTION, Kind.NEXT_STEP, Kind.SHARED})


@dataclass(frozen=True)
class TurnEnd:
    """The owner's last message was followed by a turn end, and nothing since."""

    unanswered: UnansweredPrompt | None = None


def turn_end(
    items: dict[int, ConversationItem], images: Mapping[int, int] | None = None, local: Collection[int] = ()
) -> TurnEnd | None:
    """None while a turn may be under way: no turn end yet, a message after the last one, or work since. `images`:
    how many pictures each prompt (by seq) was sent with, which Retry cannot send again; `local`: the prompts (by seq)
    that ran a local command, which asks for no reply."""
    ordered = [items[s] for s in sorted(items)]
    last = next((i for i in reversed(range(len(ordered))) if ordered[i].kind == Kind.RESULT), None)
    if last is None or any(i.kind == Kind.PROMPT or i.kind in WORK for i in ordered[last + 1 :]):
        return None
    prompt = next((i for i in reversed(range(last)) if ordered[i].kind == Kind.PROMPT), None)
    if prompt is None:
        return TurnEnd()
    turn = ordered[prompt + 1 : last]
    if any(i.kind == Kind.RESULT for i in turn):  # that message's turn ended before: this one is a later turn's
        return TurnEnd()
    failed = ordered[last].status == ItemStatus.ERROR
    replied = any(i.kind in REPLIES for i in turn)
    worked = any(i.kind in WORK for i in turn)
    if replied or (worked and not failed) or ordered[prompt].seq in local:
        return TurnEnd()
    asked = ordered[prompt]
    return TurnEnd(UnansweredPrompt(text=asked.text or "", at=asked.at, images=(images or {}).get(asked.seq, 0)))


def after_turn_end(session: Session, end: TurnEnd | None) -> Session:
    """A session as its conversation's last turn end says: not working on hooks alone, and its unanswered message."""
    if end is None:
        return session
    update: dict[str, object] = {"unanswered": end.unanswered}
    if session.state == AgentState.BUSY and session.state_source == StateSource.HOOK:
        update |= {"state": AgentState.IDLE, "state_source": StateSource.REMOTE}
    return session.model_copy(update=update)
