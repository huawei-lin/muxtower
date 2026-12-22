"""A shown conflict against captures and reports that interleave with it outside the writer lock."""

from unittest.mock import Mock

import pytest

from tests import screens, test_pane_threads
from tests.test_conflicting_roots import answers_refused, conflicted
from tests.test_missed_switch import open_files
from tests.test_pane_threads import OTHER, THREAD, Pane

pane = test_pane_threads.pane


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
    checks.pressed(p.sid)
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
