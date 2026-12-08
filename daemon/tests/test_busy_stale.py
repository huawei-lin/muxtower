"""A "working" hook no Stop followed (an interrupt, a dialog that ended the turn): the screen's idle input box,
long enough, ends it; Claude Code's screen at work, however long the turn, never does."""

import pytest

from muxtower.hooks.events import HookEvent, apply_event
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.live import HookState, ScreenState, merge
from muxtower.sessions.models import StateSource
from tests import screens

RUNTIMES = load_runtimes(None)
CLAUDE = RUNTIMES["claude-code"]
STALE = CLAUDE.config.busy_stale_seconds


def shown(text: str, since: float) -> ScreenState:
    return ScreenState(CLAUDE.classify(text), text, since)


def test_claude_code_stops_believing_a_working_hook() -> None:
    assert STALE >= 30  # well past a redraw, still minutes short of the 21 h a missed Stop used to last


@pytest.mark.parametrize(
    "text",
    [screens.BASH_SILENT, screens.SUBAGENT, screens.COMPACTING, screens.API_RETRY, screens.REPLYING],
)
def test_a_long_turn_stays_busy(text: str) -> None:
    hook = HookState(AgentState.BUSY, at=0)
    assert CLAUDE.classify(text).state == AgentState.BUSY
    assert merge(hook, shown(text, 1), now=10 * STALE, busy_stale=STALE).state == AgentState.BUSY


def test_its_own_transcript_view_hides_work_and_is_no_sign_it_stopped() -> None:
    found = CLAUDE.classify(screens.TRANSCRIPT_VIEW)
    assert (found.state, found.rule, found.box) == (AgentState.IDLE, None, False)
    hook = HookState(AgentState.BUSY, at=0)
    assert merge(hook, shown(screens.TRANSCRIPT_VIEW, 1), now=10 * STALE, busy_stale=STALE).state == AgentState.BUSY


@pytest.mark.parametrize("text", [screens.IDLE_BOX, screens.INTERRUPTED, screens.LOGIN_ESCAPED, screens.IDLE])
def test_a_working_hook_no_stop_followed_ends_once_the_box_shows_idle(text: str) -> None:
    hook = apply_event(None, HookEvent(hook_event_name="UserPromptSubmit"))
    assert hook is not None and hook.state == AgentState.BUSY
    found = CLAUDE.classify(text)
    assert (found.state, found.rule, found.box) == (AgentState.IDLE, None, True)
    idle = ScreenState(found, text, hook.at + 1)
    assert merge(hook, idle, now=hook.at + STALE, busy_stale=STALE).state == AgentState.BUSY  # not long enough yet
    after = merge(hook, idle, now=hook.at + 1 + STALE + 1, busy_stale=STALE)
    assert (after.state, after.source, after.pending) == (AgentState.IDLE, StateSource.SCREEN, None)


def test_a_dialog_that_ended_the_turn_leaves_no_dialog_behind() -> None:
    """/login during the turn, then Esc: the dialog shows while it is up, then the box, idle in time."""
    hook = HookState(AgentState.BUSY, at=0)
    login = merge(hook, shown(screens.LOGIN_CODE, 5), now=6, busy_stale=STALE)
    assert login.state == AgentState.NEEDS_ANSWER and login.pending is not None and login.pending.login
    escaped = shown(screens.LOGIN_ESCAPED, 20)
    assert merge(hook, escaped, now=21, busy_stale=STALE).state == AgentState.BUSY
    assert merge(hook, escaped, now=21 + STALE, busy_stale=STALE).state == AgentState.IDLE


def test_a_hook_since_the_screen_went_idle_starts_the_wait_again() -> None:
    idle = shown(screens.IDLE_BOX, 0)
    later = HookState(AgentState.BUSY, at=STALE)  # a tool call: the agent works, the screen not redrawn yet
    assert merge(later, idle, now=STALE + 1, busy_stale=STALE).state == AgentState.BUSY


def test_the_box_is_known_only_for_a_runtime_that_names_one() -> None:
    assert RUNTIMES["codex"].classify(screens.CODEX_INTERRUPTED).box is True
    assert RUNTIMES["codex"].classify(screens.CODEX_ERROR).box is True
    assert RUNTIMES["opencode"].classify("> ").box is None
