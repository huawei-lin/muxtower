"""AutoApprover reliability: verify-and-retry swallowed keypresses, back-to-back dialogs, sweep recovery, and caps."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.approval import auto as auto_mod
from muxtower.approval.auto import AutoApprover
from muxtower.hooks.events import HookEvent, apply_event
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.models import CreateSession, UpdateSession
from tests import screens
from tests.conftest import FakeTmux


async def _wait_for(predicate: Any, timeout: float = 2.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        assert asyncio.get_running_loop().time() < deadline, "condition not met before timeout"
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("runtime", "dialog_screen", "idle_screen", "confirm_count"),
    [
        ("claude-code", screens.PERMISSION, screens.IDLE, 2),
        ("codex", screens.CODEX_COMMAND, screens.CODEX_IDLE, 2),
        ("antigravity", screens.ANTIGRAVITY_FILE_EDIT, "─" * 60 + "\n> \n" + "─" * 60 + "\n? for shortcuts\n", 2),
    ],
)
async def test_auto_approve_retries_when_first_keypress_is_swallowed(
    app: FastAPI,
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    runtime: str,
    dialog_screen: str,
    idle_screen: str,
    confirm_count: int,
) -> None:
    """When a newly mounted dialog swallows the first approval keypress (e.g. Claude Code's input guard on
    Monitor/permission prompts), AutoApprover verifies the dialog is still on screen and retries until it clears."""
    monkeypatch.setattr(auto_mod, "VERIFY_SECONDS", 0.03)
    monkeypatch.setattr(auto_mod, "SWEEP_SECONDS", 0.2)

    created = app.state.sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path), name="worker"))
    app.state.directory.update(created.id, UpdateSession(auto_approve=True))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == created.tmux_session)
    pane.screen = dialog_screen

    enters = 0
    orig_send_key = tmux.send_key

    def flaky_send_key(ref: Any, key: str) -> None:
        nonlocal enters
        orig_send_key(ref, key)
        if key == "Enter":
            enters += 1
            if enters >= confirm_count:
                pane.screen = idle_screen

    monkeypatch.setattr(tmux, "send_key", flaky_send_key)

    app.state.monitor.tick()
    task = asyncio.create_task(AutoApprover(app.state.approvals, app.state.audit).run_loop(app.state.bus))
    await asyncio.sleep(0)
    try:
        app.state.bus.publish(f"attention:{created.id}", None)
        await _wait_for(lambda: pane.screen == idle_screen)
        await asyncio.sleep(0.08)  # settle: no extra keypresses after the dialog closed
        assert enters == confirm_count
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_auto_approve_handles_back_to_back_dialogs_without_leaving_attention(
    app: FastAPI,
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two consecutive permission prompts where state never leaves needs_permission are both auto-approved."""
    monkeypatch.setattr(auto_mod, "VERIFY_SECONDS", 0.03)
    monkeypatch.setattr(auto_mod, "SWEEP_SECONDS", 0.5)

    created = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="worker"))
    app.state.directory.update(created.id, UpdateSession(auto_approve=True))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == created.tmux_session)

    dialog1 = screens.PERMISSION
    dialog2 = screens.PERMISSION.replace("rm -rf build/", "ruff check")
    assert dialog2 != dialog1
    pane.screen = dialog1

    enters = 0
    orig_send_key = tmux.send_key

    def advance_on_enter(ref: Any, key: str) -> None:
        nonlocal enters
        orig_send_key(ref, key)
        if key == "Enter":
            enters += 1
            pane.screen = dialog2 if enters == 1 else screens.IDLE

    monkeypatch.setattr(tmux, "send_key", advance_on_enter)

    app.state.monitor.tick()
    task = asyncio.create_task(AutoApprover(app.state.approvals, app.state.audit).run_loop(app.state.bus))
    await asyncio.sleep(0)
    try:
        app.state.bus.publish(f"attention:{created.id}", None)
        await _wait_for(lambda: pane.screen == screens.IDLE)
        await asyncio.sleep(0.08)
        assert enters == 2
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_auto_approve_skips_retry_when_newer_busy_hook_confirms_acceptance(
    app: FastAPI,
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If a PostToolUse/BUSY hook arrives after sending keys (even before the terminal redraws), do not resend."""
    monkeypatch.setattr(auto_mod, "VERIFY_SECONDS", 0.04)
    monkeypatch.setattr(auto_mod, "SWEEP_SECONDS", 0.5)

    created = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="worker"))
    app.state.directory.update(created.id, UpdateSession(auto_approve=True))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == created.tmux_session)
    pane.screen = screens.PERMISSION

    enters = 0
    orig_send_key = tmux.send_key

    def accept_with_hook_only(ref: Any, key: str) -> None:
        nonlocal enters
        orig_send_key(ref, key)
        if key == "Enter":
            enters += 1
            live = app.state.sessions.live_of(created.id)
            live.hook = apply_event(live.hook, HookEvent(hook_event_name="PostToolUse"))

    monkeypatch.setattr(tmux, "send_key", accept_with_hook_only)

    app.state.monitor.tick()
    task = asyncio.create_task(AutoApprover(app.state.approvals, app.state.audit).run_loop(app.state.bus))
    await asyncio.sleep(0)
    try:
        app.state.bus.publish(f"attention:{created.id}", None)
        await _wait_for(lambda: enters == 1)
        await asyncio.sleep(0.12)
        assert enters == 1
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_auto_approve_caps_attempts_on_stubborn_dialog_and_recovers_on_new_screen(
    app: FastAPI,
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unresponsive dialog is retried up to MAX_APPROVE_ATTEMPTS then left quiet until the screen changes."""
    monkeypatch.setattr(auto_mod, "VERIFY_SECONDS", 0.01)
    monkeypatch.setattr(auto_mod, "SWEEP_SECONDS", 0.03)
    monkeypatch.setattr(auto_mod, "MAX_APPROVE_ATTEMPTS", 3)

    created = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="worker"))
    app.state.directory.update(created.id, UpdateSession(auto_approve=True))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == created.tmux_session)
    pane.screen = screens.PERMISSION

    app.state.monitor.tick()
    approver = AutoApprover(app.state.approvals, app.state.audit)
    task = asyncio.create_task(approver.run_loop(app.state.bus))
    await asyncio.sleep(0)
    try:
        app.state.bus.publish(f"attention:{created.id}", None)
        await _wait_for(lambda: sum(1 for _, k in pane.sent if k == "Enter") == 3)
        await asyncio.sleep(0.12)  # several sweep intervals pass with zero additional sends
        assert sum(1 for _, k in pane.sent if k == "Enter") == 3

        # Once a different dialog appears on screen, the sweep resumes approving it.
        next_dialog = screens.PERMISSION.replace("rm -rf build/", "ls -la")
        assert next_dialog != pane.screen
        pane.screen = next_dialog
        await _wait_for(lambda: sum(1 for _, k in pane.sent if k == "Enter") >= 4)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_auto_approve_sweep_recovers_preexisting_prompt_and_ignores_no_choice_dialog(
    app: FastAPI,
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The periodic sweep approves an already-pending prompt (e.g. after daemon restart) without needing a new
    attention event, and never sends keys to a dialog with no approving default (peer-message)."""
    monkeypatch.setattr(auto_mod, "VERIFY_SECONDS", 0.02)
    monkeypatch.setattr(auto_mod, "SWEEP_SECONDS", 0.03)

    s1 = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="pending"))
    s2 = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="peer"))
    app.state.directory.update(s1.id, UpdateSession(auto_approve=True))
    app.state.directory.update(s2.id, UpdateSession(auto_approve=True))

    p1 = next(p for p in tmux.panes.values() if p.info.session_name == s1.tmux_session)
    p2 = next(p for p in tmux.panes.values() if p.info.session_name == s2.tmux_session)
    p1.screen = screens.PERMISSION
    p2.screen = screens.PEER_MESSAGE

    orig_send_key = tmux.send_key

    def clear_p1(ref: Any, key: str) -> None:
        orig_send_key(ref, key)
        if ref.pane_id == p1.info.pane_id and key == "Enter":
            p1.screen = screens.IDLE

    monkeypatch.setattr(tmux, "send_key", clear_p1)

    app.state.monitor.tick()
    # Start run_loop AFTER the prompts are already on screen (no attention:* event published).
    task = asyncio.create_task(AutoApprover(app.state.approvals, app.state.audit).run_loop(app.state.bus))
    try:
        await _wait_for(lambda: p1.screen == screens.IDLE)
        await asyncio.sleep(0.1)
        assert p1.sent == [("key", "Down"), ("key", "Enter")]
        assert p2.sent == []
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


def test_narrow_wrapped_claude_permission_dialog_is_recognised() -> None:
    """On a narrow 58-column phone pane, wrapped option labels can push 'Do you want to proceed?' past 12 lines."""
    cc = load_runtimes(None)["claude-code"]
    narrow_monitor_dialog = "\n".join(
        [
            "──────────────────────────────────────────────────────────",
            " Monitor",
            "",
            "   Monitor training progress every 3 minutes on pod",
            "",
            " Do you want to proceed?",
            " ❯ 1. Yes",
            "   2. Yes, and don't ask again for similar monitor",
            "      commands during this session in",
            "      /home/user/projects/Unified_Latent_Reasoning",
            "      with long wrapped description lines",
            "   3. No, and tell Claude what to do differently",
            "      (esc to cancel and explain what to change",
            "      instead of running this command)",
            "",
            " Esc to cancel · Tab to amend · ctrl+e to explain",
            "   ⏵⏵ auto mode on · 1 shell · ↓ to manage",
            "   extra status line 1",
            "   extra status line 2",
        ]
    )
    res = cc.classify(narrow_monitor_dialog)
    assert res.state == AgentState.NEEDS_PERMISSION
    assert res.menu is not None and len(res.menu.options) == 3
    assert cc.choose_option(res.state, res.menu.options) == "1"
