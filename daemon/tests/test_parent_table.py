"""Where the kernel lists no children of a process, who started whom is read from every process: once per tick of
the capture loop, not once per pane, and afresh for a check made just before input is sent."""

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.infra import procfs
from muxtower.infra.procfs import Children, family, one_parent_table
from muxtower.sessions.claude_processes import ClaudeProcesses
from muxtower.sessions.models import CreateSession
from tests.fakes import FakeTmux


def _process(proc: Path, pid: int, parent: int) -> None:
    (proc / str(pid)).mkdir(parents=True)
    # A command name may hold anything, a parenthesis and spaces too.
    (proc / str(pid) / "stat").write_text(f"{pid} (a) b (c) S {parent} 1 1 0")


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """One entry per reading of every process's parent."""
    made: list[int] = []
    original = Children._parents

    def counted(self: Children):  # type: ignore[no-untyped-def]
        made.append(1)
        return original(self)

    monkeypatch.setattr(procfs.Children, "_parents", counted)
    return made


def test_searches_share_one_table_and_a_pid_it_lacks_is_read_for_once(tmp_path: Path, reads: list[int]) -> None:
    for pid, parent in ((10, 1), (11, 10), (12, 11), (20, 1)):
        _process(tmp_path, pid, parent)
    with one_parent_table():
        assert list(family(10, Children(tmp_path), 3)) == [10, 11, 12]
        assert list(family(20, Children(tmp_path), 3)) == [20]
        assert len(reads) == 1
        _process(tmp_path, 30, 1)  # a pane started since, with its agent
        _process(tmp_path, 31, 30)
        assert list(family(30, Children(tmp_path), 3)) == [30, 31]
        assert len(reads) == 2
        for _ in range(3):  # gone: one fresh read, not one a search
            assert list(family(99, Children(tmp_path), 3)) == [99]
        assert len(reads) == 3
    _process(tmp_path, 21, 20)
    assert list(family(20, Children(tmp_path), 3)) == [20, 21]  # outside: afresh


def test_a_tick_reads_the_processes_once_and_sees_one_started_meanwhile_on_the_next(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reads: list[int]
) -> None:
    app = make_app()
    proc, home = tmp_path / "proc", tmp_path / "claude"
    (home / "sessions").mkdir(parents=True)
    ids = []
    for i in range(4):
        made = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name=f"s{i}"))
        pane = tmux.pane(app.state.sessions.repo.get(made.id).pane)
        pane.info = replace(pane.info, pid=100 + i)
        _process(proc, 100 + i, 1)
        ids.append(made.id)
    monitor = app.state.monitor
    monitor.processes = ClaudeProcesses(home, proc)
    monitor.service.account_readers = None

    def agent(pid: int, parent: int) -> None:
        _process(proc, pid, parent)
        (home / "sessions" / f"{pid}.json").write_text(json.dumps({"pid": pid, "bridgeSessionId": f"session_{pid}"}))

    last = app.state.sessions.repo.get(ids[3]).pane
    capture = tmux.capture

    def starts_an_agent_mid_tick(pane, *args, **kwargs):  # type: ignore[no-untyped-def]
        if pane == last and not (proc / "203").exists():
            agent(203, 103)  # after the table was read, before its own pane is looked at
        return capture(pane, *args, **kwargs)

    monkeypatch.setattr(tmux, "capture", starts_an_agent_mid_tick)
    agent(200, 100)
    reads.clear()
    fresh: list[list[int]] = []
    monitor.after_tick = [lambda: fresh.append(list(family(103, Children(proc), 3)))]
    monitor.tick()
    assert len(reads) == 2  # the tick's one, and the check after it, which is not given the tick's
    assert fresh == [[103, 203]]
    live = app.state.sessions.live
    assert live[ids[0]].remote_id == "cse_200"
    monitor.tick()
    assert live[ids[3]].remote_id == "cse_203"
