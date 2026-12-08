from datetime import UTC, datetime

from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import Capabilities, Session, StateSource
from muxtower.sessions.ports import SessionSource
from muxtower.sessions.turns import MIN_BUSY_SECONDS, SETTLE_SECONDS, TurnWatcher

CAPS = Capabilities(screen=True, conversation=False, keys=[], resize=False, terminate=False, rename=False)


def at(state: AgentState, sid: str = "s1", source: StateSource = StateSource.HOOK) -> Session:
    now = datetime.now(UTC)
    return Session(
        id=sid, name=sid, runtime="claude-code", cwd="/w", source=SessionSource.ADOPTED, capabilities=CAPS,
        state=state, state_source=source, matched_rule=None, needs_attention=state == AgentState.NEEDS_ANSWER,
        pending=None, last_message=None, auto_approve=False, can_auto_approve=False, created_at=now, updated_at=now,
    )  # fmt: skip


def run(watcher: TurnWatcher, steps: list[tuple[float, AgentState]]) -> list[float]:
    """When (at which step time) a finished turn was announced."""
    return [t for t, state in steps if watcher.observe([at(state)], t)]


def test_a_turn_finishes_once_after_settling() -> None:
    busy, idle = AgentState.BUSY, AgentState.IDLE
    first = SETTLE_SECONDS + 20
    steps = [(0.0, idle), (1.0, busy), (20.0, idle), (25.0, idle), (first, idle), (first + 10, idle)]
    assert run(TurnWatcher(), steps) == [first]


def test_flicker_short_turns_and_questions_do_not_count() -> None:
    busy, idle, asks = AgentState.BUSY, AgentState.IDLE, AgentState.NEEDS_ANSWER
    late = 100 + SETTLE_SECONDS
    # a moment of idle inside a long turn, then it goes on: announced once, at the real end
    assert run(
        TurnWatcher(), [(0, idle), (1, busy), (10, idle), (12, busy), (60, idle), (60 + SETTLE_SECONDS, idle)]
    ) == [60 + SETTLE_SECONDS]
    # too short to be a task
    assert run(TurnWatcher(), [(0, idle), (1, busy), (1 + MIN_BUSY_SECONDS / 2, idle), (late, idle)]) == []
    # stops to ask: the attention alert covers it
    assert run(TurnWatcher(), [(0, idle), (1, busy), (30, asks), (40, idle), (late, idle)]) == []


def test_sessions_seen_at_startup_are_only_learned() -> None:
    watcher = TurnWatcher()
    assert watcher.observe([at(AgentState.IDLE, "a"), at(AgentState.IDLE, "b")], 0) == []
    assert watcher.observe([at(AgentState.IDLE, "a")], 100) == []


def test_idle_because_a_working_hook_went_stale_is_no_finished_turn() -> None:
    """The owner's Esc (no Stop follows it), or a transcript view hiding work: no unread mark, no push."""
    watcher = TurnWatcher()
    stale = StateSource.STALE_HOOK
    steps = [(0.0, AgentState.BUSY, StateSource.HOOK), (70.0, AgentState.IDLE, stale), (90.0, AgentState.IDLE, stale)]
    assert [t for t, state, source in steps if watcher.observe([at(state, source=source)], t)] == []
    # Its next turn, ended by a Stop, is announced as ever.
    later = [(100.0, AgentState.BUSY, StateSource.HOOK), (120.0, AgentState.IDLE, StateSource.HOOK)]
    later.append((120.0 + SETTLE_SECONDS, AgentState.IDLE, StateSource.HOOK))
    assert [t for t, state, source in later if watcher.observe([at(state, source=source)], t)] == [120 + SETTLE_SECONDS]


def test_a_turn_that_ended_with_no_reply_is_no_finished_turn() -> None:
    """Remote Control's log ended the turn with nothing said to the owner's message: no unread mark, no "finished"
    push; the app shows that message with Retry (`unanswered`)."""
    from muxtower.sessions.models import UnansweredPrompt

    watcher = TurnWatcher()
    remote = StateSource.REMOTE
    unanswered = at(AgentState.IDLE, source=remote).model_copy(update={"unanswered": UnansweredPrompt(text="hi")})
    assert watcher.observe([at(AgentState.BUSY)], 0) == []
    for t in (20.0, 20 + SETTLE_SECONDS, 60.0):
        assert watcher.observe([unanswered], t) == []
    # One that ended with a reply is announced as ever, wherever the end was read.
    watcher.observe([at(AgentState.BUSY)], 100)
    watcher.observe([at(AgentState.IDLE, source=remote)], 120)
    assert watcher.observe([at(AgentState.IDLE, source=remote)], 120 + SETTLE_SECONDS) == ["s1"]
