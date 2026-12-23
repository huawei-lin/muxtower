"""A "working" hook no Stop followed (an interrupt, a dialog that ended the turn): the screen's idle input box,
long enough, ends it; Claude Code's screen at work, however long the turn, never does."""

from pathlib import Path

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
    assert (found.state, found.rule, found.box_missing) == (AgentState.IDLE, None, True)
    hook = HookState(AgentState.BUSY, at=0)
    assert merge(hook, shown(screens.TRANSCRIPT_VIEW, 1), now=10 * STALE, busy_stale=STALE).state == AgentState.BUSY


@pytest.mark.parametrize("text", [screens.IDLE_BOX, screens.INTERRUPTED, screens.LOGIN_ESCAPED, screens.IDLE])
def test_a_working_hook_no_stop_followed_ends_once_the_box_shows_idle(text: str) -> None:
    hook = apply_event(None, HookEvent(hook_event_name="UserPromptSubmit"))
    assert hook is not None and hook.state == AgentState.BUSY
    found = CLAUDE.classify(text)
    assert (found.state, found.rule, found.box_missing) == (AgentState.IDLE, None, False)
    idle = ScreenState(found, text, hook.at + 1)
    assert merge(hook, idle, now=hook.at + STALE, busy_stale=STALE).state == AgentState.BUSY  # not long enough yet
    after = merge(hook, idle, now=hook.at + 1 + STALE + 1, busy_stale=STALE)
    assert (after.state, after.source, after.pending) == (AgentState.IDLE, StateSource.STALE_HOOK, None)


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


def test_the_box_is_known_only_for_a_runtime_that_names_one(tmp_path: Path) -> None:
    assert not RUNTIMES["codex"].classify(screens.CODEX_INTERRUPTED).box_missing
    assert not RUNTIMES["codex"].classify(screens.CODEX_ERROR).box_missing
    assert not RUNTIMES["opencode"].classify(screens.OPENCODE_IDLE).box_missing
    (tmp_path / "shell.toml").write_text('name = "shell"\nbinary = "sh"\n')
    assert not load_runtimes(tmp_path)["shell"].classify("> ").box_missing  # it names no box: none can be missing


HIDDEN = CLAUDE.config.busy_stale_hidden


def test_without_the_box_a_working_hook_still_ends_after_a_far_longer_wait() -> None:
    """The transcript view may hide work: it keeps "working" past busy_stale_seconds, not for hours."""
    assert HIDDEN > 5 * STALE
    hook = HookState(AgentState.BUSY, at=0)
    view = shown(screens.TRANSCRIPT_VIEW, 1)
    assert merge(hook, view, now=1 + HIDDEN - 1, busy_stale=STALE, busy_stale_hidden=HIDDEN).state == AgentState.BUSY
    assert merge(hook, view, now=1 + HIDDEN + 1, busy_stale=STALE, busy_stale_hidden=HIDDEN).state == AgentState.IDLE


def test_codex_gone_to_a_shell_is_not_working_forever() -> None:
    codex = RUNTIMES["codex"]
    text = (  # it exited (or crashed) under an adopted pane's shell, which stays
        "› Write an essay.\n• An essay begins here\n\n"
        "Token usage: total=1,204 input=980 output=224\n"
        "To continue this session, run codex resume 0199a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b\n"
        "user@build-box:~/projects/web$ "
    )
    found = codex.classify(text)
    assert (found.rule, found.box_missing) == (None, True)
    c = codex.config
    hook = HookState(AgentState.BUSY, at=0)
    screen = ScreenState(found, text, 1)
    waits = {"busy_stale": c.busy_stale_seconds, "busy_stale_hidden": c.busy_stale_hidden}
    assert merge(hook, screen, now=1 + c.busy_stale_seconds + 1, **waits).state == AgentState.BUSY
    after = merge(hook, screen, now=1 + c.busy_stale_hidden + 1, **waits)
    assert (after.state, after.source) == (AgentState.IDLE, StateSource.STALE_HOOK)


def test_the_hidden_wait_defaults_to_the_box_s() -> None:
    config = RUNTIMES["codex"].config.model_copy(update={"busy_stale_hidden_seconds": None})
    assert config.busy_stale_hidden == config.busy_stale_seconds


def test_live_background_tasks_prevent_busy_hook_from_expiring() -> None:
    """An explicit background-wait BUSY hook stays alive past busy_stale_hidden while live background tasks
    remain visible on screen, expires on busy_stale once they clear on an idle prompt box, and never traps
    a regular foreground BUSY hook whose Stop was missed while an unrelated background shell stays open."""
    bg_hook = HookState(AgentState.BUSY, at=0, background=True)
    idle = shown(screens.IDLE_BOX, 1)
    still = merge(
        bg_hook, idle, now=1 + 10 * HIDDEN, busy_stale=STALE, busy_stale_hidden=HIDDEN, has_background_tasks=True
    )
    assert (still.state, still.source) == (AgentState.BUSY, StateSource.HOOK)
    cleared = merge(
        bg_hook, idle, now=1 + STALE + 1, busy_stale=STALE, busy_stale_hidden=HIDDEN, has_background_tasks=False
    )
    assert (cleared.state, cleared.source) == (AgentState.IDLE, StateSource.STALE_HOOK)

    # Without background_keeps_busy (e.g. runtimes whose Stop hook explicitly reports whether background work
    # remains), a regular foreground BUSY hook still expires on busy_stale.
    fg_hook = HookState(AgentState.BUSY, at=0, background=False)
    expired_fg = merge(
        fg_hook, idle, now=1 + STALE + 1, busy_stale=STALE, busy_stale_hidden=HIDDEN, has_background_tasks=True
    )
    assert (expired_fg.state, expired_fg.source) == (AgentState.IDLE, StateSource.STALE_HOOK)

    # With background_keeps_busy=True (Claude Code / Codex), visible background tasks keep an otherwise-idle
    # session BUSY even after a Stop hook, without overruling errors or attention prompts.
    idle_hook = HookState(AgentState.IDLE, at=2)
    active_bg = merge(
        idle_hook,
        idle,
        now=10,
        busy_stale=STALE,
        busy_stale_hidden=HIDDEN,
        has_background_tasks=True,
        background_keeps_busy=True,
    )
    assert (active_bg.state, active_bg.source, active_bg.matched_rule) == (
        AgentState.BUSY,
        StateSource.SCREEN,
        "background-tasks",
    )
    done_bg = merge(
        idle_hook,
        idle,
        now=10,
        busy_stale=STALE,
        busy_stale_hidden=HIDDEN,
        has_background_tasks=False,
        background_keeps_busy=True,
    )
    assert (done_bg.state, done_bg.source) == (AgentState.IDLE, StateSource.HOOK)

    err_hook = HookState(AgentState.ERROR, at=2, detail="rate limited")
    err_with_bg = merge(
        err_hook,
        idle,
        now=10,
        busy_stale=STALE,
        busy_stale_hidden=HIDDEN,
        has_background_tasks=True,
        background_keeps_busy=True,
    )
    assert (err_with_bg.state, err_with_bg.source) == (AgentState.ERROR, StateSource.HOOK)

    perm_hook = HookState(AgentState.NEEDS_PERMISSION, at=2, tool_name="Monitor")
    perm_with_bg = merge(
        perm_hook,
        idle,
        now=10,
        busy_stale=STALE,
        busy_stale_hidden=HIDDEN,
        has_background_tasks=True,
        background_keeps_busy=True,
    )
    assert (perm_with_bg.state, perm_with_bg.source) == (AgentState.NEEDS_PERMISSION, StateSource.HOOK)


def test_claude_and_codex_stay_busy_while_background_tasks_are_visible_after_stop(app, tmux, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Claude Code ("1 shell, 1 monitor") and Codex ("1 background terminal running") remain BUSY after a Stop
    hook while background tasks are visible, flip to IDLE once they disappear, and still allow accepting a
    faint prompt suggestion at the idle prompt box."""
    from muxtower.sessions.models import CreateSession

    cc = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path)))
    cc_pane = next(p for p in tmux.panes.values() if p.info.session_name == cc.tmux_session)
    cc_pane.screen = (
        "✻ Cooked for 1s · done 8:02 AM · 1 shell, 1 monitor still running\n"
        "──────────────────────────────────────────────────────────\n"
        "❯ 还有多久\n"
        "──────────────────────────────────────────────────────────\n"
        "  ⏵⏵ auto mode on · 1 shell, 1 monitor · ↓ to manage\n"
    )
    cc_pane.ansi = (
        "──────────────────────────────────────────────────────────\n"
        "❯ \x1b[2m还有多久\x1b[0m\n"
        "──────────────────────────────────────────────────────────\n"
        "  ⏵⏵ auto mode on · 1 shell, 1 monitor · ↓ to manage\n"
    )
    live = app.state.sessions.live_of(cc.id)
    live.hook = apply_event(None, HookEvent(hook_event_name="Stop"))
    app.state.monitor.tick()

    view = app.state.directory.get(cc.id)
    assert view.state == AgentState.BUSY
    assert view.background_tasks == ["1 shell", "1 monitor"]
    assert view.suggestion == "还有多久"

    # Accepting the faint suggestion at the prompt box still works while background tasks keep state BUSY.
    app.state.directory.accept_suggestion(cc.id, "还有多久")
    assert cc_pane.sent == [("key", "Right"), ("key", "Enter")]

    # Once the background shell and monitor exit, the session settles back to IDLE.
    cc_pane.screen = screens.IDLE_BOX
    cc_pane.ansi = screens.IDLE_BOX
    app.state.monitor.tick()
    done_view = app.state.directory.get(cc.id)
    assert done_view.state == AgentState.IDLE
    assert done_view.background_tasks == []

    # Codex: background terminal running also keeps BUSY after Stop and clears to IDLE when finished.
    cx = app.state.sessions.create(CreateSession(runtime="codex", cwd=str(tmp_path)))
    cx_pane = next(p for p in tmux.panes.values() if p.info.session_name == cx.tmux_session)
    cx_pane.screen = "› \n  1 background terminal running · /ps to view\n"
    app.state.sessions.live_of(cx.id).hook = apply_event(None, HookEvent(hook_event_name="Stop"))
    app.state.monitor.tick()
    cx_view = app.state.directory.get(cx.id)
    assert cx_view.state == AgentState.BUSY
    assert cx_view.background_tasks == ["1 background terminal running"]

    cx_pane.screen = screens.CODEX_IDLE
    app.state.monitor.tick()
    cx_done = app.state.directory.get(cx.id)
    assert cx_done.state == AgentState.IDLE
    assert cx_done.background_tasks == []


def test_hook_state_dump_preserves_elapsed_wall_age_across_restarts() -> None:
    """Reloading a persisted hook after a daemon restart keeps its real elapsed age instead of resetting to 0."""
    import json
    import time

    hook = HookState(AgentState.BUSY, at=time.monotonic() - 5.0, background=True)
    dumped = json.loads(hook.dump())
    assert dumped["background"] is True
    assert "wall" in dumped
    # Simulate the hook having been saved 300 seconds ago before a daemon restart.
    dumped["wall"] = time.time() - 300.0
    reloaded = HookState.load(json.dumps(dumped))
    assert reloaded.background is True
    assert 295.0 <= time.monotonic() - reloaded.at <= 305.0

    # Legacy rows without `wall` fall back to `age` and default `background` to False.
    legacy = {"state": "busy", "age": 12.0, "tool_name": None, "detail": None, "last_message": None, "questions": []}
    old = HookState.load(json.dumps(legacy))
    assert old.background is False
    assert 10.0 <= time.monotonic() - old.at <= 15.0


def test_daemon_restart_immediately_expires_stale_busy_hook_on_quiet_idle_pane(app, tmux, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """After a daemon restart, a persisted BUSY hook older than busy_stale on a pane whose last tmux activity
    was also older than busy_stale settles to IDLE on the very first monitor tick (instead of waiting another
    busy_stale or busy_stale_hidden window)."""
    import dataclasses
    import json
    import time

    from muxtower.sessions.models import CreateSession

    created = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path)))
    pane = next(iter(tmux.panes.values()))
    pane.screen = screens.IDLE_BOX
    pane.info = dataclasses.replace(pane.info, activity=int(time.time() - STALE - 120))

    # Persist an old background-wait BUSY hook from 3 minutes ago, then clear in-memory live state (restart).
    stale_hook = json.loads(HookState(AgentState.BUSY, at=time.monotonic(), background=True).dump())
    stale_hook["wall"] = time.time() - STALE - 120
    app.state.sessions.repo.save_hook_state(created.id, json.dumps(stale_hook))
    app.state.sessions.live.clear()

    app.state.monitor.tick()
    eff = app.state.sessions.effective(app.state.sessions.record(created.id))
    assert (eff.state, eff.source) == (AgentState.IDLE, StateSource.STALE_HOOK)


def test_selective_keeps_busy_patterns_keep_matching_entries_busy_only(app, tmux, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """A runtime with keeps_busy=False and keeps_busy_patterns keeps only matching background items BUSY
    (even after Stop or with no hook), while non-matching items (such as daemon tasks) remain IDLE after Stop."""
    from muxtower.runtimes.spec import load_runtimes
    from muxtower.sessions.models import CreateSession

    (tmp_path / "custom.toml").write_text(
        """
name = "custom"
binary = "custom"
default_state = "idle"
prompt = '^─{8,}[^\\n]*\\n>[^\\n]*\\n─{8,}[^\\n]*(?:\\n[^\\n]*){0,12}\\Z'
[background_tasks]
lines = [
  '^[ \\t]*●[ \\t]+((?:\\[\\d{2}:\\d{2}:\\d{2}\\][ \\t]+)?\\S[^\\n]*?\\brunning\\b[^\\n]*)$',
  '^[ \\t]*●[ \\t]+(Agent\\([^\\n]+\\)[ \\t]+·[ \\t]+\\S[^\\n]*)$',
]
keeps_busy_patterns = ['^Agent\\(']
last_lines = 10
"""
    )
    app.state.sessions.runtimes["custom"] = load_runtimes(tmp_path)["custom"]
    created = app.state.sessions.create(CreateSession(runtime="custom", cwd=str(tmp_path)))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == created.tmux_session)
    rule = "─" * 50

    # Daemon task after Stop stays IDLE (keeps_busy is False and entry does not match keeps_busy_patterns).
    pane.screen = f"{rule}\n>\n{rule}\n  ● [10:00:00] dev server running\n{rule}\n? for shortcuts\n"
    app.state.sessions.live_of(created.id).hook = apply_event(None, HookEvent(hook_event_name="Stop"))
    app.state.monitor.tick()
    daemon_view = app.state.directory.get(created.id)
    assert daemon_view.state == AgentState.IDLE
    assert daemon_view.background_tasks == ["[10:00:00] dev server running"]

    # Subagent entry matches keeps_busy_patterns -> stays BUSY even after Stop.
    pane.screen = f"{rule}\n>\n{rule}\n  ● Agent(self: Worker) · Model  Generating · 20m42s\n{rule}\n? for shortcuts\n"
    app.state.monitor.tick()
    sub_view = app.state.directory.get(created.id)
    assert sub_view.state == AgentState.BUSY
    assert sub_view.background_tasks == ["Agent(self: Worker) · Model Generating · 20m42s"]

    # Once the subagent clears, the session returns to IDLE.
    pane.screen = f"{rule}\n>\n{rule}\n? for shortcuts\n"
    app.state.monitor.tick()
    done_view = app.state.directory.get(created.id)
    assert done_view.state == AgentState.IDLE
    assert done_view.background_tasks == []


def test_goal_is_only_read_below_the_prompt_and_never_pins_busy(app, tmux, tmp_path) -> None:  # type: ignore[no-untyped-def]
    from muxtower.sessions.models import CreateSession

    session = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path)))
    pane = next(iter(tmux.panes.values()))
    rule = "─" * 42
    draft = f"  /goal active\n{rule}\n❯ /goal paused\n{rule}\n"
    for footer, expected, tasks in [
        ("  ⏵⏵ auto mode on · /goal active · 1 timer", "active", ["1 timer"]),
        ("  /goal paused · ↓ to manage", "paused", []),
        ("  ? for shortcuts", None, []),
    ]:
        pane.screen = draft + footer
        app.state.monitor.tick()
        view = app.state.directory.get(session.id)
        assert view.goal == expected
        assert view.background_tasks == tasks and view.state != AgentState.BUSY


def test_antigravity_background_wait_stays_busy_past_stale_and_survives_panel_and_restart(app, tmux, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Antigravity Stop(fullyIdle=False) sets HookState.background=True so a running non-daemon background
    command keeps the session BUSY past busy_stale (and across restart), while Stop(fullyIdle=True) with a
    daemon task stays IDLE and clearing the task settles to IDLE."""
    import json
    import time

    from muxtower.hooks.agy import AgyHooks
    from muxtower.runtimes.spec import PANEL, Classification
    from muxtower.sessions.live import ScreenState
    from muxtower.sessions.models import CreateSession

    session = app.state.sessions.create(CreateSession(runtime="antigravity", cwd=str(tmp_path)))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == session.tmux_session)
    rule = "─" * 60
    running_screen = (
        f"{rule}\n>\n{rule}\n"
        "  ● [11:57:36] cd /srv/app && claude -p review ... running\n"
        f"{rule}\n"
        "? for shortcuts   auto · Gemini Neon · high · 1 task(s) · /tasks\n"
    )
    pane.screen = running_screen
    bg_event = AgyHooks().event(json.dumps({"hookEventName": "Stop", "fullyIdle": False}).encode())
    bg_hook = apply_event(None, bg_event)
    assert bg_hook is not None and bg_hook.state == AgentState.BUSY and bg_hook.background is True

    # Age the persisted BackgroundWait hook well past busy_stale (20s) and simulate a daemon restart.
    aged = json.loads(bg_hook.dump())
    aged["wall"] = time.time() - 600.0
    app.state.sessions.repo.save_hook_state(session.id, json.dumps(aged))
    app.state.sessions.live.clear()

    app.state.monitor.tick()
    view = app.state.directory.get(session.id)
    assert view.state == AgentState.BUSY
    assert view.background_tasks == ["[11:57:36] cd /srv/app && claude -p review ... running"]

    # Opening an agent panel while background tasks are visible does not drop BUSY to STALE_HOOK / IDLE.
    panel_screen = ScreenState(
        Classification(AgentState.IDLE, "status-panel", kind=PANEL, detail="status"), running_screen, since=1.0
    )
    under_panel = merge(
        HookState(AgentState.BUSY, at=0.0, background=True),
        panel_screen,
        now=1000.0,
        busy_stale=20.0,
        busy_stale_hidden=600.0,
        has_background_tasks=True,
    )
    assert under_panel.state == AgentState.BUSY

    # A final Stop(fullyIdle=True) with a daemon still listed in the tray settles to IDLE.
    done_event = AgyHooks().event(json.dumps({"hookEventName": "Stop", "fullyIdle": True}).encode())
    live = app.state.sessions.live_of(session.id)
    live.hook = apply_event(live.hook, done_event)
    app.state.monitor.tick()
    assert app.state.directory.get(session.id).state == AgentState.IDLE

    # And a BackgroundWait whose task disappears from an idle screen expires cleanly once busy_stale passes.
    live.hook = HookState(AgentState.BUSY, at=time.monotonic() - 120.0, background=True)
    assert live.screen is not None
    live.screen.since = time.monotonic() - 120.0
    pane.screen = f"{rule}\n>\n{rule}\n? for shortcuts\n"
    app.state.monitor.tick()
    assert app.state.directory.get(session.id).state == AgentState.IDLE


def test_ready_idle_rule_yields_to_background_keeps_busy_without_hooks() -> None:
    """When a runtime's explicit idle rule matches (e.g. Antigravity `ready` or OpenCode `idle`),
    a visible task matching `background_tasks.keeps_busy_patterns` must still keep the session BUSY
    even with no hook state (adopted pane or pre-hook startup)."""
    agy = RUNTIMES["antigravity"]
    rule = "─" * 24
    subagent_screen = f"{rule}\n> \n{rule}\n  ● Agent(Researcher) · scanning\n{rule}\n? for shortcuts\n"
    cls = agy.classify(subagent_screen)
    assert (cls.state, cls.rule) == (AgentState.IDLE, "ready")
    tasks = agy.background_tasks_of(subagent_screen)
    assert agy.background_tasks_keep_busy(tasks)
    eff = merge(
        None,
        ScreenState(cls, subagent_screen, since=0.0, dialog_authoritative=False),
        now=5.0,
        busy_stale=20.0,
        busy_stale_hidden=600.0,
        has_background_tasks=bool(tasks),
        background_keeps_busy=True,
    )
    assert (eff.state, eff.matched_rule) == (AgentState.BUSY, "background-tasks")
