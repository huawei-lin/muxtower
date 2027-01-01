from muxtower.runtimes.models import AgentState, Option
from muxtower.runtimes.spec import Classification, Menu
from muxtower.sessions.live import (
    BUSY_DIALOG_GRACE_SECONDS,
    ERROR_GRACE_SECONDS,
    STALE_HOOK_SECONDS,
    HookState,
    ScreenState,
    merge,
)
from muxtower.sessions.models import StateSource


def screen(state: AgentState, since: float, rule: str | None = "r", options: list[Option] | None = None) -> ScreenState:
    return ScreenState(Classification(state, rule, Menu(options, 0) if options else None), "", since)


def test_hook_attention_wins_and_takes_options_from_screen() -> None:
    hook = HookState(AgentState.NEEDS_PERMISSION, at=10, tool_name="Bash", detail="rm -rf build/")
    eff = merge(hook, screen(AgentState.NEEDS_PERMISSION, 9, options=[Option(key="1", label="Yes")]), now=11)
    assert eff.source == StateSource.HOOK
    assert eff.pending and eff.pending.detail == "rm -rf build/" and eff.pending.options[0].key == "1"


def test_hook_attention_before_dialog_is_drawn() -> None:
    hook = HookState(AgentState.NEEDS_PERMISSION, at=10)
    eff = merge(hook, screen(AgentState.IDLE, 5, rule=None), now=10.5)
    assert eff.state == AgentState.NEEDS_PERMISSION
    assert eff.pending and eff.pending.options == []


def test_busy_screen_after_hook_clears_attention() -> None:
    hook = HookState(AgentState.NEEDS_PERMISSION, at=10)
    assert merge(hook, screen(AgentState.BUSY, 12), now=12).state == AgentState.BUSY


def test_stale_hook_attention_expires() -> None:
    hook = HookState(AgentState.NEEDS_PERMISSION, at=10)
    eff = merge(hook, screen(AgentState.IDLE, 10, rule=None), now=10 + STALE_HOOK_SECONDS + 1)
    assert eff.state == AgentState.IDLE


def test_screen_only_detection_without_hooks() -> None:
    eff = merge(None, screen(AgentState.NEEDS_ANSWER, 1), now=2)
    assert eff.state == AgentState.NEEDS_ANSWER and eff.source == StateSource.SCREEN


def test_hook_idle_beats_default_screen_state() -> None:
    eff = merge(HookState(AgentState.IDLE, at=1), screen(AgentState.IDLE, 1, rule=None), now=2)
    assert eff.source == StateSource.HOOK


def test_a_hook_that_says_busy_is_believed_until_the_screen_has_shown_nothing_at_work_for_a_while() -> None:
    hook = HookState(AgentState.BUSY, at=10)
    idle = screen(AgentState.IDLE, 12, rule=None)
    assert merge(hook, idle, now=500).state == AgentState.BUSY  # the default: always believed
    assert merge(hook, idle, now=20, busy_stale=20).state == AgentState.BUSY  # not for long enough yet
    eff = merge(hook, idle, now=33, busy_stale=20)  # the turn failed: no Stop will ever come
    assert eff.state == AgentState.IDLE and eff.source == StateSource.STALE_HOOK
    assert merge(hook, screen(AgentState.BUSY, 12), now=500, busy_stale=20).state == AgentState.BUSY  # visibly working


def test_a_hook_since_the_screen_showed_a_dialog_s_words_wins() -> None:
    """The words quoted in a reply or a diff: the hook that came after says what the agent is doing."""
    quoted = screen(AgentState.NEEDS_ANSWER, 10)
    assert merge(HookState(AgentState.BUSY, at=11), quoted, now=12).state == AgentState.BUSY
    assert merge(HookState(AgentState.IDLE, at=11), quoted, now=12).state == AgentState.IDLE
    # A dialog drawn after the last hook (one no hook reports) is still believed.
    assert merge(HookState(AgentState.IDLE, at=9), quoted, now=12).state == AgentState.NEEDS_ANSWER
    # Trust dialogs come before any hook: once one came, the screen's trust is words on it.
    assert merge(HookState(AgentState.IDLE, at=1), screen(AgentState.NEEDS_TRUST, 10), now=12).state == AgentState.IDLE
    assert merge(None, screen(AgentState.NEEDS_TRUST, 10), now=12).state == AgentState.NEEDS_TRUST
    # An error stands with the Stop that came with it; a hook well after it says the agent went on.
    error = screen(AgentState.ERROR, 10)
    assert merge(HookState(AgentState.IDLE, at=11), error, now=12).state == AgentState.ERROR
    assert merge(HookState(AgentState.IDLE, at=9), error, now=12).state == AgentState.ERROR
    assert merge(HookState(AgentState.IDLE, at=10 + ERROR_GRACE_SECONDS + 1), error, now=30).state == AgentState.IDLE


def test_a_limit_s_reset_time_reaches_the_pending_action() -> None:
    from datetime import UTC, datetime

    resets = datetime(2026, 12, 22, 6, 11, tzinfo=UTC)
    shown = ScreenState(Classification(AgentState.ERROR, "limit", None, resets_at=resets, detail="Limit"), "", 1.0)
    effective = merge(None, shown, now=2.0)
    assert effective.pending is not None and effective.pending.resets_at == resets
    asked = ScreenState(
        Classification(AgentState.NEEDS_ANSWER, "limit", Menu([Option(key="1", label="Wait")], 0), resets_at=resets),
        "",
        1.0,
    )
    hooked = merge(HookState(AgentState.NEEDS_ANSWER, at=1.5), asked, now=2.0)
    assert hooked.pending is not None and hooked.pending.resets_at == resets


def test_dialog_still_on_screen_past_busy_grace_surfaces_after_parallel_hook() -> None:
    """A BUSY hook (e.g. parallel tool PostToolUse, subagent, or relay lag) only overrules an on-screen
    dialog briefly; if the dialog is still sitting there past BUSY_DIALOG_GRACE_SECONDS, believe the screen."""
    dialog = screen(
        AgentState.NEEDS_PERMISSION,
        10,
        options=[Option(key="1", label="Yes, allow tool call"), Option(key="2", label="No, deny tool call")],
    )
    busy = HookState(AgentState.BUSY, at=10.5)
    assert merge(busy, dialog, now=11.0).state == AgentState.BUSY
    eff = merge(busy, dialog, now=10.5 + BUSY_DIALOG_GRACE_SECONDS + 0.1)
    assert eff.state == AgentState.NEEDS_PERMISSION and eff.source == StateSource.SCREEN
    assert eff.pending is not None and len(eff.pending.options) == 2
    # An IDLE (Stop) hook still overrules a quoted dialog permanently.
    assert merge(HookState(AgentState.IDLE, at=10.5), dialog, now=100.0).state == AgentState.IDLE


def test_stop_hook_ends_lingering_or_quoted_busy_screen() -> None:
    """An IDLE (Stop) hook that arrived since the screen started matching a busy rule ends it
    (redraw lag or a reply quoting working text), while new work starting after Stop still shows busy."""
    busy = screen(AgentState.BUSY, 10, rule="working")
    ended = merge(HookState(AgentState.IDLE, at=11), busy, now=12)
    assert ended.state == AgentState.IDLE and ended.source == StateSource.HOOK
    # Same timestamp (Stop arrives in the same instant as the screen was classified busy): Stop wins.
    assert merge(HookState(AgentState.IDLE, at=10), busy, now=12).state == AgentState.IDLE
    # New work visibly starting after the last Stop hook (e.g. slash command without a hook) still wins.
    restarted = merge(HookState(AgentState.IDLE, at=9), busy, now=12)
    assert restarted.state == AgentState.BUSY and restarted.source == StateSource.SCREEN
    # Without hooks (adopted pane), screen busy still wins.
    assert merge(None, busy, now=12).state == AgentState.BUSY


def boxed(state: AgentState, since: float, shown: bool | None, box_since: float | None = None) -> ScreenState:
    """A screen whose rules saw `state` (no rule), its input box shown or not (None: the runtime names none)."""
    found = Classification(state, None, None, box_shown=shown, box_missing=shown is False)
    return ScreenState(found, "", since, box_since=box_since)


def test_a_hook_s_question_stands_while_the_screen_shows_neither_a_known_dialog_nor_the_box() -> None:
    """The rules miss a dialog (one they do not know, a layout not seen yet): the question is still asked."""
    hook = HookState(AgentState.NEEDS_ANSWER, at=10, tool_name="AskUserQuestion")
    eff = merge(hook, boxed(AgentState.IDLE, 10, False), now=10 + 120, busy_stale_hidden=600)
    assert (eff.state, eff.source) == (AgentState.NEEDS_ANSWER, StateSource.HOOK)


def test_the_box_back_at_the_bottom_ends_a_hook_s_question() -> None:
    hook = HookState(AgentState.NEEDS_ANSWER, at=10)
    back = boxed(AgentState.IDLE, 10, True, box_since=50)
    assert merge(hook, back, now=55, busy_stale_hidden=600).state == AgentState.NEEDS_ANSWER  # back only 5 s
    assert merge(hook, back, now=50 + STALE_HOOK_SECONDS + 1, busy_stale_hidden=600).state == AgentState.IDLE


def test_work_on_screen_ends_a_hook_s_question_at_once() -> None:
    hook = HookState(AgentState.NEEDS_ANSWER, at=10)
    assert merge(hook, boxed(AgentState.BUSY, 12, False), now=12).state == AgentState.BUSY


def test_a_hook_s_question_without_the_box_for_the_hidden_wait_is_a_stale_hook() -> None:
    """As a stale "working": said as such, so no turn counts it as finished."""
    hook = HookState(AgentState.NEEDS_ANSWER, at=10)
    eff = merge(hook, boxed(AgentState.IDLE, 10, False), now=10 + 601, busy_stale_hidden=600)
    assert (eff.state, eff.source) == (AgentState.IDLE, StateSource.STALE_HOOK)


def test_no_runtime_holds_a_hook_s_prompt_forever() -> None:
    """A runtime without busy_stale_hidden_seconds (busy_stale_seconds 0, "always" for a hook's busy): the prompt
    still goes stale after HOOK_PROMPT_HIDDEN_SECONDS, wherever merge is called from."""
    from muxtower.runtimes.spec import RuntimeConfig
    from muxtower.sessions.live import HOOK_PROMPT_HIDDEN_SECONDS

    config = RuntimeConfig(name="plain", binary="plain")
    assert config.busy_stale_hidden_seconds is None and config.busy_stale_hidden == 0
    hook = HookState(AgentState.NEEDS_ANSWER, at=10)
    hidden = boxed(AgentState.IDLE, 10, False)
    stands = merge(
        hook, hidden, 10 + HOOK_PROMPT_HIDDEN_SECONDS - 1, config.busy_stale_seconds, config.busy_stale_hidden
    )
    assert stands.state == AgentState.NEEDS_ANSWER
    for gone in (
        merge(hook, hidden, 10 + HOOK_PROMPT_HIDDEN_SECONDS + 1, config.busy_stale_seconds, config.busy_stale_hidden),
        merge(hook, hidden, 10 + HOOK_PROMPT_HIDDEN_SECONDS + 1),  # a caller that passes nothing
    ):
        assert (gone.state, gone.source) == (AgentState.IDLE, StateSource.STALE_HOOK)


def test_a_runtime_that_names_no_box_ends_a_hook_s_prompt_as_before() -> None:
    hook = HookState(AgentState.NEEDS_PERMISSION, at=10)
    assert merge(hook, boxed(AgentState.IDLE, 10, None), now=10 + STALE_HOOK_SECONDS + 1).state == AgentState.IDLE


def test_a_later_hook_of_any_kind_ends_the_prompt() -> None:
    """A deny, then the model's next tool call: the PreToolUse moves the session on, whatever the screen says."""
    from muxtower.hooks.events import AskingTools, HookEvent, apply_event

    asking = AskingTools(questions=frozenset({"AskUserQuestion"}))
    hook = apply_event(None, HookEvent(hook_event_name="PreToolUse", tool_name="AskUserQuestion"), asking)
    assert hook is not None and hook.state == AgentState.NEEDS_ANSWER
    for notice in ("permission_prompt", "idle_prompt", "elicitation_dialog"):
        kept = apply_event(hook, HookEvent(hook_event_name="Notification", notification_type=notice), asking)
        assert kept is hook, notice  # the notices of the same prompt keep it, questions and all
    moved = apply_event(hook, HookEvent(hook_event_name="PreToolUse", tool_name="Bash"), asking)
    assert moved is not None and moved.state == AgentState.BUSY
    assert merge(moved, boxed(AgentState.IDLE, 5, False), now=moved.at + 1).state == AgentState.BUSY


def test_busy_hook_stays_busy_while_terminal_output_keeps_changing() -> None:
    """When Monitor refreshes `screen.since` as terminal output streams in, a BUSY hook stays BUSY even past
    `busy_stale_seconds` without a new tool hook; once output stops for longer than `busy_stale_seconds`, it
    expires cleanly to STALE_HOOK / IDLE."""
    hook = HookState(AgentState.BUSY, at=10.0)
    streaming = ScreenState(
        Classification(AgentState.IDLE, None, box_shown=True),
        text="• Streaming line 42\n› Ask Codex to do anything",
        since=45.0,
    )
    still_streaming = merge(hook, streaming, now=50.0, busy_stale=20.0, busy_stale_hidden=600.0)
    assert (still_streaming.state, still_streaming.source) == (AgentState.BUSY, StateSource.HOOK)

    quiet = merge(hook, streaming, now=70.0, busy_stale=20.0, busy_stale_hidden=600.0)
    assert (quiet.state, quiet.source) == (AgentState.IDLE, StateSource.STALE_HOOK)
