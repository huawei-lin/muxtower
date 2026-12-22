"""A native side chat shares the terminal even if its hooks arrive late or never arrive."""

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.agents.codex import processes
from muxtower.approval.auto import AutoApprover
from muxtower.errors import Conflict
from muxtower.sessions.models import UpdateSession
from tests import screens
from tests.fakes import FakeTmux
from tests.test_codex import THREAD
from tests.test_codex_restart import OTHER
from tests.test_pane_threads import SIDE, Pane


@pytest.fixture
def terminal(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Pane:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    p = Pane(make_app, tmux, tmp_path)
    p.sessions.update(p.sid, UpdateSession(auto_approve=True))
    p.hook("SessionStart")
    return p


def auto(p: Pane) -> AutoApprover:
    return AutoApprover(p.app.state.approvals, p.app.state.mcp.session_tools.audit)


async def guarded(p: Pane) -> None:
    assert p.sessions.get(p.sid).auto_approve
    await auto(p)._try(p.sid)
    assert not p.pane.sent
    assert not p.sessions.get(p.sid).can_auto_approve
    with pytest.raises(Conflict, match="Terminal"):
        p.app.state.approvals.approve(p.sid, None)
    with pytest.raises(Conflict, match="Terminal"):
        p.app.state.approvals.deny(p.sid)
    assert not p.pane.sent


@pytest.mark.parametrize("order", [(THREAD, SIDE), (SIDE, THREAD)], ids=["main-first", "side-first"])
async def test_open_attachment_before_any_side_hook(
    terminal: Pane, order: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    p = terminal
    # Directory iteration order is unspecified. Supply the kernel's answer in both orders.
    monkeypatch.setattr(processes, "open_files", lambda pids, proc: [str(p.path(thread)) for thread in order])
    p.pane.screen = screens.CODEX_COMMAND
    tick = p.monitor.tick()
    await guarded(p)
    assert p.sid not in tick.attention
    assert p.sessions.transcript_of(p.sid) == str(p.path(THREAD))
    # Losing sight of the side rollout cannot prove which composer now has focus.
    monkeypatch.setattr(processes, "open_files", lambda pids, proc: [str(p.path(THREAD))])
    p.capture(screens.CODEX_COMMAND)
    await guarded(p)


@pytest.mark.parametrize("automatic", [False, True])
async def test_ordinary_fork_after_new_still_allows_approval(terminal: Pane, automatic: bool) -> None:
    p = terminal
    p.hook("SessionStart", OTHER)
    p.hook("PermissionRequest", OTHER, tool_name="Bash")
    p.pane.screen = screens.CODEX_COMMAND
    p.monitor.tick()
    assert p.sessions.record(p.sid).agent_id == OTHER
    assert p.sessions.get(p.sid).can_auto_approve
    if automatic:
        await auto(p)._try(p.sid)
    else:
        p.app.state.approvals.approve(p.sid, None)
    assert p.pane.sent == [("key", "Enter")]


async def test_side_close_then_new_and_restart_keep_approval_guard(
    terminal: Pane, make_app: Callable[..., FastAPI]
) -> None:
    p = terminal
    p.hook("SessionStart", SIDE)
    p.hook("SessionEnd", SIDE)
    p.hook("SessionStart", OTHER)
    p.hook("PermissionRequest", OTHER, tool_name="Bash")
    p.capture(screens.CODEX_COMMAND)
    await guarded(p)
    p.start(make_app)
    p.capture(screens.CODEX_COMMAND)
    assert p.sessions.get(p.sid).state == "needs_permission"
    await guarded(p)


def clean_tick(p: Pane, screen: str) -> None:
    (p.fds / "3").symlink_to(p.path(THREAD))
    p.pane.screen = screen
    p.monitor.tick()
    assert p.sessions.transcript_of(p.sid) == str(p.path(THREAD))
    assert p.sessions.get(p.sid).can_auto_approve


async def close_and_restart(p: Pane, make_app: Callable[..., FastAPI]) -> None:
    assert not p.pane.sent
    (p.fds / "4").unlink()
    # Restart before the monitor ever sees the second file. Only the action could have saved the guard.
    assert not p.sessions.get(p.sid).can_auto_approve
    p.start(make_app)
    p.pane.screen = screens.CODEX_COMMAND
    await guarded(p)


@pytest.mark.parametrize("action", ["approve", "deny", "auto"])
async def test_attachment_opens_between_capture_and_answer(
    terminal: Pane, make_app: Callable[..., FastAPI], action: str
) -> None:
    p = terminal
    p.hook("PermissionRequest", tool_name="Bash")
    clean_tick(p, screens.CODEX_COMMAND)
    assert auto(p)._eligible(p.sid)
    # The side chat draws the very same menu before any hook or new monitor tick.
    (p.fds / "4").symlink_to(p.path(SIDE))
    if action == "auto":
        await auto(p)._try(p.sid)
    elif action == "approve":
        with pytest.raises(Conflict, match="Terminal"):
            p.app.state.approvals.approve(p.sid, None)
    else:
        with pytest.raises(Conflict, match="Terminal"):
            p.app.state.approvals.deny(p.sid)
    await close_and_restart(p, make_app)


@pytest.mark.parametrize("manual", [False, True], ids=["automatic", "unsent-button"])
async def test_attachment_opens_between_capture_and_enter_retry(
    terminal: Pane, make_app: Callable[..., FastAPI], manual: bool
) -> None:
    p = terminal
    clean_tick(p, "› hello\n\n  ? for shortcuts\n")
    checks = p.app.state.terminal.submits
    record = p.sessions.record(p.sid)
    checks.clock = lambda: 0
    checks.expect(p.sid, record.pane, p.sessions.runtime_of(record), "hello", 0, [])
    checks.pressed(p.sid)
    checks.clock = lambda: 10
    if manual:
        checks.check()
        checks.clock = lambda: 20
        checks.check()
        assert p.pane.sent == [("key", "Enter")] * 2
        p.pane.sent.clear()
        checks.clock = lambda: 30
        checks.check()
        waiting = checks.unsent(p.sid)
        assert waiting
        (p.fds / "4").symlink_to(p.path(SIDE))
        with pytest.raises(Conflict, match="Terminal"):
            checks.resolve(p.sid, waiting.id, send=True)
    else:
        (p.fds / "4").symlink_to(p.path(SIDE))
        checks.check()
    await close_and_restart(p, make_app)


def test_answer_ignores_other_process_and_account_attachments(
    terminal: Pane, tmp_path_factory: pytest.TempPathFactory
) -> None:
    p = terminal
    p.hook("PermissionRequest", tool_name="Bash")
    clean_tick(p, screens.CODEX_COMMAND)
    unrelated = p.proc / "456" / "fd"
    unrelated.mkdir(parents=True)
    (unrelated / "3").symlink_to(p.path(SIDE))
    foreign = tmp_path_factory.mktemp("account") / "sessions" / p.path(SIDE).name
    foreign.parent.mkdir()
    foreign.write_bytes(p.path(SIDE).read_bytes())
    (p.fds / "4").symlink_to(foreign)
    p.app.state.approvals.approve(p.sid, None)
    assert p.pane.sent == [("key", "Enter")]
    assert p.sessions.get(p.sid).can_auto_approve
