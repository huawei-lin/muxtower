"""A novel verified root open beside the main: unknown, never a switch, until an identity is verified."""

from collections.abc import Callable
from unittest.mock import Mock

import pytest
from fastapi import FastAPI

from muxtower.approval.auto import AutoApprover
from muxtower.errors import Conflict
from muxtower.sessions.models import UpdateSession
from tests import screens, test_pane_threads
from tests.test_missed_switch import NEWER_COMPLETE, open_files
from tests.test_pane_threads import OTHER, SIDE, THREAD, Pane

pane = test_pane_threads.pane


def conflicted(p: Pane, monkeypatch: pytest.MonkeyPatch, *, latched: bool = False) -> Mock:
    """X main with a reply and a dialog on screen, then Y (never shown) reports while both are open."""
    p.hook("SessionStart")
    if latched:
        p.hook("SessionStart", SIDE)
    p.hook("Stop", THREAD, last_assistant_message="old")
    p.sessions.update(p.sid, UpdateSession(auto_approve=True))
    p.capture(screens.CODEX_IDLE)
    open_files(p, THREAD, OTHER)
    publish = Mock()
    monkeypatch.setattr(p.app.state.bus, "publish", publish)
    return publish


async def answers_refused(p: Pane) -> None:
    p.pane.screen = screens.CODEX_COMMAND
    p.monitor._captured.clear()
    p.monitor.tick()
    approvals = p.app.state.approvals
    with pytest.raises(Conflict, match="Terminal"):
        approvals.approve(p.sid, None)
    with pytest.raises(Conflict, match="Terminal"):
        approvals.deny(p.sid)
    await AutoApprover(approvals, p.app.state.mcp.session_tools.audit)._try(p.sid)
    assert not p.pane.sent


async def test_unknown_without_a_switch_and_announced_once(pane: Pane, monkeypatch: pytest.MonkeyPatch) -> None:
    p = pane
    publish = conflicted(p, monkeypatch)
    before = p.sessions.get(p.sid)
    for _ in range(3):
        p.hook("Stop", OTHER, last_assistant_message="unverified")
    s = p.sessions
    live = s.live_of(p.sid)
    view = s.get(p.sid)
    assert live.main_thread == s.record(p.sid).agent_id == THREAD and live.conflict == OTHER
    assert view.state == "unknown" and view.last_message is None and not view.capabilities.conversation
    assert view.updated_at == before.updated_at
    publish.assert_called_once_with("sessions", None)
    with pytest.raises(Conflict):
        p.app.state.directory.conversation(p.sid, 0, 10)
    await answers_refused(p)
    checks = p.app.state.terminal.submits
    checks.clock = lambda: 0
    record = s.record(p.sid)
    checks.expect(p.sid, record.pane, s.runtime_of(record), "hello", 0, [])
    p.pane.screen = "› hello\n\n  ? for shortcuts\n"
    for now in (10, 20):
        checks.clock = lambda now=now: now
        checks.check()
    assert not p.pane.sent
    p.hook("Stop", THREAD, last_assistant_message="late")  # the main's own report: still unknown
    assert s.get(p.sid).state == "unknown" and s.get(p.sid).last_message is None


@pytest.mark.parametrize("latched", [False, True])
@pytest.mark.parametrize("verified", ["old-alone", "new-alone", "resume-old", "start-new"])
def test_cleared_only_by_a_verified_identity(
    pane: Pane, monkeypatch: pytest.MonkeyPatch, verified: str, latched: bool
) -> None:
    p = pane
    conflicted(p, monkeypatch, latched=latched)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    s = p.sessions
    live = s.live_of(p.sid)
    assert live.conflict == OTHER
    p.capture(screens.CODEX_IDLE)  # both still open: unchanged
    assert live.conflict == OTHER
    if verified == "old-alone":
        open_files(p, THREAD)
        p.capture(screens.CODEX_IDLE)
    elif verified == "new-alone":
        open_files(p, OTHER)
        p.hook("Stop", OTHER, last_assistant_message="current")
    elif verified == "resume-old":
        p.hook("SessionStart", source="resume")
    else:
        p.hook("SessionStart", OTHER)
    expected = OTHER if verified in ("new-alone", "start-new") else THREAD
    assert live.conflict is None and live.main_thread == expected
    assert live.multiple_threads is latched  # a side chat's guard stays apart
    if verified == "old-alone":
        assert s.get(p.sid).last_message == "old"
    if verified == "new-alone":
        assert s.get(p.sid).last_message == "current"
    p.hook("Stop", THREAD if expected == OTHER else OTHER, last_assistant_message="late")
    assert live.main_thread == expected  # a former root's late report never rebinds


@pytest.mark.parametrize("between", ["same-root-start", "pending", "switch"])
def test_a_change_between_the_check_and_the_lock_voids_the_conflict(
    pane: Pane, monkeypatch: pytest.MonkeyPatch, between: str
) -> None:
    p = pane
    conflicted(p, monkeypatch)
    check = p.sessions.only_open
    p.file(NEWER_COMPLETE)

    def racing(record: object, thread: str) -> tuple[bool | None, int]:
        found = check(record, thread)
        if between == "same-root-start":
            p.hook("SessionStart", source="resume")
        elif between == "pending":
            p.path(NEWER_COMPLETE).write_text("")
            p.hook("SessionStart", NEWER_COMPLETE)
        else:
            p.hook("SessionStart", NEWER_COMPLETE)
        return found

    monkeypatch.setattr(p.sessions, "only_open", racing)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    live = p.sessions.live_of(p.sid)
    assert live.conflict is None
    assert live.main_thread == (NEWER_COMPLETE if between == "switch" else THREAD)


def test_ordinary_new_and_resume_are_unaffected(pane: Pane) -> None:
    p = pane
    p.hook("SessionStart")
    p.hook("Stop", THREAD, last_assistant_message="old")
    open_files(p, THREAD, OTHER)  # Codex may keep the previous rollout open
    p.hook("SessionStart", OTHER)
    p.hook("Stop", OTHER, last_assistant_message="new")
    live = p.sessions.live_of(p.sid)
    assert live.main_thread == OTHER and live.conflict is None
    assert p.sessions.get(p.sid).last_message == "new"
    p.hook("SessionStart", source="resume")
    p.hook("Stop", THREAD, last_assistant_message="back")
    assert live.main_thread == THREAD and live.conflict is None
    assert p.sessions.get(p.sid).last_message == "back"


async def test_restart_keeps_the_conflict_until_the_main_is_alone(
    pane: Pane, monkeypatch: pytest.MonkeyPatch, make_app: Callable[..., FastAPI]
) -> None:
    p = pane
    conflicted(p, monkeypatch)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    p.start(make_app)  # both still open
    save = Mock(wraps=p.sessions.repo.save_hook_state)
    monkeypatch.setattr(p.sessions.repo, "save_hook_state", save)
    live = p.sessions.live_of(p.sid)
    assert live.conflict == OTHER and p.sessions.get(p.sid).last_message is None
    await answers_refused(p)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    p.capture(screens.CODEX_IDLE)
    assert live.conflict == OTHER and not save.called  # unchanged: nothing written again
    open_files(p, THREAD)
    p.capture(screens.CODEX_IDLE)
    assert live.conflict is None and p.sessions.get(p.sid).last_message == "old"
    p.start(make_app)
    assert p.sessions.live_of(p.sid).conflict is None


def test_no_delivery_proof_and_no_conversation_while_unknown(pane: Pane, monkeypatch: pytest.MonkeyPatch) -> None:
    p = pane
    conflicted(p, monkeypatch)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    submitted = Mock()
    monkeypatch.setattr(p.sessions, "prompt_submitted", submitted)
    p.hook("UserPromptSubmit", THREAD)
    assert not submitted.called
    directory = p.app.state.directory
    assert p.sid not in directory.transcript_paths()
    with pytest.raises(Conflict):
        directory.conversation(p.sid, 0, 10)
    p.hook("SessionStart", source="resume")
    assert p.sessions.live_of(p.sid).conflict is None
    p.hook("UserPromptSubmit", THREAD)
    submitted.assert_called_once_with(p.sid)


async def test_a_capture_read_before_the_conflict_cannot_clear_it(pane: Pane, monkeypatch: pytest.MonkeyPatch) -> None:
    p = pane
    conflicted(p, monkeypatch)
    open_files(p, THREAD)
    reader = p.monitor.processes
    sample = reader.open_threads

    def racing(pid: int) -> tuple[tuple[str, ...], bool]:
        found = sample(pid)  # the main alone, read before the new root opened
        open_files(p, THREAD, OTHER)
        p.hook("Stop", OTHER, last_assistant_message="unverified")
        return found

    monkeypatch.setattr(reader, "open_threads", racing)
    p.capture(screens.CODEX_IDLE)
    monkeypatch.setattr(reader, "open_threads", sample)
    assert p.sessions.live_of(p.sid).conflict == OTHER
    await answers_refused(p)


async def test_repeated_evidence_during_a_sole_root_read_keeps_the_conflict(
    pane: Pane, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = pane
    conflicted(p, monkeypatch)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    open_files(p, THREAD)
    reader = p.monitor.processes
    strict = reader.only_root
    save = Mock(wraps=p.sessions.repo.save_hook_state)

    def racing(pid: int, thread: str) -> bool | None:
        found = strict(pid, thread)
        if thread == THREAD:  # the capture's read: then the same conflict is seen again
            open_files(p, THREAD, OTHER)
            monkeypatch.setattr(p.sessions.repo, "save_hook_state", save)
            p.hook("Stop", OTHER, last_assistant_message="unverified")
        return found

    monkeypatch.setattr(reader, "only_root", racing)
    p.capture(screens.CODEX_IDLE)
    monkeypatch.setattr(reader, "only_root", strict)
    assert p.sessions.live_of(p.sid).conflict == OTHER and not save.called
    await answers_refused(p)


async def test_an_incomplete_root_beside_the_main_does_not_clear_it(
    pane: Pane, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = pane
    conflicted(p, monkeypatch)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    p.path(OTHER).write_text("")  # now incomplete: open_threads leaves it out
    p.capture(screens.CODEX_IDLE)
    live = p.sessions.live_of(p.sid)
    assert live.conflict == OTHER
    await answers_refused(p)
    p.pane.sent.clear()
    open_files(p, THREAD)  # a fresh read of the main alone
    p.capture(screens.CODEX_IDLE)
    assert live.conflict is None


async def test_a_resolve_before_the_read_keeps_fresh_evidence(pane: Pane, monkeypatch: pytest.MonkeyPatch) -> None:
    p = pane
    conflicted(p, monkeypatch)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    check = p.sessions.only_open

    def racing(record: object, thread: str) -> tuple[bool | None, int]:
        open_files(p, THREAD)  # the new root closed a moment: a capture reads the main alone and clears
        p.capture(screens.CODEX_IDLE)
        assert p.sessions.live_of(p.sid).conflict is None
        open_files(p, THREAD, OTHER)  # open again before this report's own read
        return check(record, thread)

    monkeypatch.setattr(p.sessions, "only_open", racing)
    p.hook("Stop", OTHER, last_assistant_message="unverified")  # delayed: its first pass came before the capture
    monkeypatch.setattr(p.sessions, "only_open", check)
    live = p.sessions.live_of(p.sid)
    assert live.conflict == OTHER and p.sessions.get(p.sid).state == "unknown"
    await answers_refused(p)
    checks = p.app.state.terminal.submits
    record = p.sessions.record(p.sid)
    checks.clock = lambda: 0
    checks.expect(p.sid, record.pane, p.sessions.runtime_of(record), "hello", 0, [])
    p.pane.screen = "› hello\n\n  ? for shortcuts\n"
    for now in (10, 20):
        checks.clock = lambda now=now: now
        checks.check()
    assert not p.pane.sent
    open_files(p, THREAD)
    p.capture(screens.CODEX_IDLE)
    assert live.conflict is None and p.sessions.get(p.sid).last_message == "old"


def test_a_resolve_after_the_read_voids_its_stale_evidence(pane: Pane, monkeypatch: pytest.MonkeyPatch) -> None:
    p = pane
    conflicted(p, monkeypatch)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    check = p.sessions.only_open

    def racing(record: object, thread: str) -> tuple[bool | None, int]:
        found = check(record, thread)  # both open
        open_files(p, THREAD)  # then the new root closed, and a capture read the main alone since
        p.capture(screens.CODEX_IDLE)
        return found

    monkeypatch.setattr(p.sessions, "only_open", racing)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    assert p.sessions.live_of(p.sid).conflict is None
    assert p.sessions.live_of(p.sid).main_thread == THREAD


async def test_a_resolve_inside_the_read_window_is_read_again(pane: Pane, monkeypatch: pytest.MonkeyPatch) -> None:
    p = pane
    conflicted(p, monkeypatch)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    reader = p.monitor.processes
    strict = reader.only_root
    raced = []

    def racing(pid: int, thread: str) -> bool | None:
        if thread == OTHER and not raced:  # after the evidence was taken, before this report's own read
            raced.append(thread)
            open_files(p, THREAD)
            p.capture(screens.CODEX_IDLE)  # the main alone: resolved
            assert p.sessions.live_of(p.sid).conflict is None
            open_files(p, THREAD, OTHER)
        return strict(pid, thread)

    monkeypatch.setattr(reader, "only_root", racing)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    monkeypatch.setattr(reader, "only_root", strict)
    assert p.sessions.live_of(p.sid).conflict == OTHER
    await answers_refused(p)


def test_a_sole_read_overtaken_by_fresh_conflict_evidence_never_rebinds(
    pane: Pane, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = pane
    conflicted(p, monkeypatch)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    open_files(p, OTHER)  # the main closed a moment
    reader = p.monitor.processes
    strict = reader.only_root
    raced = []

    def racing(pid: int, thread: str) -> bool | None:
        found = strict(pid, thread)
        if thread == OTHER and not raced:  # read alone; then both open again, and seen so by another report
            raced.append(thread)
            open_files(p, THREAD, OTHER)
            p.hook("Stop", OTHER, last_assistant_message="unverified")
        return found

    monkeypatch.setattr(reader, "only_root", racing)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    live = p.sessions.live_of(p.sid)
    assert live.main_thread == THREAD and live.conflict == OTHER


@pytest.mark.parametrize("alone", [True, False])
def test_reads_that_keep_racing_are_bounded_and_withheld(
    pane: Pane, monkeypatch: pytest.MonkeyPatch, alone: bool
) -> None:
    p = pane
    p.hook("SessionStart")
    p.capture(screens.CODEX_IDLE)
    live = p.sessions.live_of(p.sid)
    reads = Mock(side_effect=lambda record, thread: (alone, live.evidence - 1))  # always overtaken
    monkeypatch.setattr(p.sessions, "only_open", reads)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    assert reads.call_count == 2
    assert live.main_thread == THREAD and live.conflict is None
    assert p.sessions.get(p.sid).last_message is None
