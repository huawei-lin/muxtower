"""A shown conflict against captures and reports that interleave with it outside the writer lock."""

import threading
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest

from muxtower.agents.codex.processes import CodexProcesses
from muxtower.infra import procfs
from muxtower.sessions.models import CreateSession
from tests import screens, test_pane_threads
from tests.fakes import FakeTmux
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


def _process(p: Pane, pid: int, parent: int) -> Path:
    folder = p.proc / str(pid)
    (folder / "fd").mkdir(parents=True, exist_ok=True)
    (folder / "stat").write_text(f"{pid} (codex) S {parent} " + "1 " * 30)
    return folder / "fd"


async def test_a_root_opened_since_the_round_read_the_processes_keeps_its_conflict(
    pane: Pane, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The round reads who started whom once, for its first pane; then a new process in the second opens another root
    and reports."""
    p, repo = pane, pane.sessions.repo
    _process(p, 123, 1)
    _process(p, 200, 1)
    other = p.sessions.create(CreateSession(runtime="codex", cwd=str(p.home)))
    first = tmux.pane(repo.get(other.id).pane)
    first.info, first.screen = replace(first.info, pid=200), screens.CODEX_IDLE
    p.hook("SessionStart")
    p.hook("Stop", THREAD, last_assistant_message="old")
    open_files(p, THREAD)
    p.capture(screens.CODEX_IDLE)
    live, mine = p.sessions.live_of(p.sid), repo.get(p.sid).pane
    listed, capture, looked = repo.list, tmux.capture, []

    def meanwhile(ref, *args, **kwargs):  # type: ignore[no-untyped-def]
        looked.append(ref)
        if ref == mine and live.conflict is None:
            assert len(looked) > 1  # the other pane was looked at: the processes are read
            (_process(p, 124, 123) / "3").symlink_to(p.path(OTHER))
            # From a thread of its own, as a request is: one from here would have the round's table.
            hook = threading.Thread(target=lambda: p.hook("Stop", OTHER, last_assistant_message="unverified"))
            hook.start()
            hook.join()
            assert live.conflict == OTHER
        return capture(ref, *args, **kwargs)

    monkeypatch.setattr(repo, "list", lambda: sorted(listed(), key=lambda r: r.id == p.sid))
    monkeypatch.setattr(tmux, "capture", meanwhile)
    p.monitor._captured.clear()
    p.monitor.tick()
    assert live.conflict == OTHER
    await answers_refused(p)
    p.pane.sent.clear()
    (p.proc / "124" / "fd" / "3").unlink()  # closed again: the next round sees the main alone
    p.monitor._captured.clear()
    p.monitor.tick()
    assert live.conflict is None


def test_the_strict_read_takes_no_answer_kept_from_the_outside_tools(
    pane: Pane, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without /proc (macOS): neither the kept table of processes nor the kept list of open files."""
    p = pane
    parents, held = {123: 1}, {123: [p.path(THREAD)]}

    def tool(argv: list[str]) -> str:
        assert argv[0] == "lsof"
        return "".join(f"n{path}\n" for pid in argv[-1].split(",") for path in held.get(int(pid), []))

    monkeypatch.setattr(procfs, "_known", {})
    monkeypatch.setattr(procfs, "libproc", lambda: None)
    monkeypatch.setattr(procfs, "_ps_parents", lambda: iter(list(parents.items())))
    monkeypatch.setattr(procfs, "_tool", tool)
    reader = CodexProcesses(p.home, tmp_path / "no-proc", binary="codex")
    with procfs.one_parent_table():
        assert len(reader.open_threads(123)[0]) == 1 and reader.only_root(123, THREAD) is True
        parents[124], held[124] = 123, [p.path(OTHER)]  # a new process of the pane
        assert len(reader.open_threads(123)[0]) == 1  # kept: seen on a later round
        assert reader.only_root(123, THREAD) is False
        del parents[124]
        held[123] = [p.path(OTHER)]  # the same process, another file
        assert reader.only_root(123, THREAD) is None
