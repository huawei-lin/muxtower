"""A partial libproc reply cannot prove that a pane holds just one conversation lock."""

import ctypes
import sqlite3
import struct
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI

from muxtower.agents.agy_files import default_home
from muxtower.agents.agy_processes import AgyProcesses
from muxtower.agents.processes import AgentProcesses
from muxtower.infra import libproc as lp
from muxtower.infra import pane_files
from muxtower.sessions.models import CreateSession
from tests.fakes import FakeTmux
from tests.test_agy_processes import FIRST, SECOND, lock, log


def descriptor(fd: int) -> bytes:
    return struct.pack("<iI", fd, lp.PROX_FDTYPE_VNODE)


class Sample:
    """Fake only the kernel calls. Exercise the real structure and byte-count checks."""

    def __init__(self, failure: str) -> None:
        self.failure = failure
        self.lists = 0

    def proc_pidinfo(self, pid: int, flavor: int, arg: int, buf: ctypes.Array[ctypes.c_char], size: int) -> int:
        assert pid == 123 and flavor == lp.PROC_PIDLISTFDS
        self.lists += 1
        if self.failure == "list":
            return 0
        if self.failure == "no-vnodes":
            buf.raw = struct.pack("<iI", 8, 2)
            return lp.FDINFO_SIZE
        if self.failure == "capacity":
            buf.raw = descriptor(8).ljust(size, b"\0")
            return size
        if self.failure == "partial":
            buf.raw = descriptor(8) + b"x"
            return lp.FDINFO_SIZE + 1
        raw = descriptor(8) + descriptor(9) if self.failure else descriptor(9)
        buf.raw = raw
        return len(raw)

    def proc_pidfdinfo(self, pid: int, fd: int, flavor: int, buf: ctypes.Array[ctypes.c_char], size: int) -> int:
        assert pid == 123 and flavor == lp.PROC_PIDFDVNODEPATHINFO
        if fd == 9 and self.failure == "short":
            return size - 1
        if fd == 9 and self.failure == "detail":
            return 0
        prefix = bytes(lp.FILEINFO_SIZE + lp.VNODE_INFO_SIZE)
        path = bytes(lock(FIRST if fd == 8 else SECOND))
        if fd == 9 and self.failure == "empty":
            path = b""
        if fd == 9 and self.failure == "unterminated":
            path = path.ljust(lp.MAXPATHLEN, b"x")
        buf.raw = (prefix + path).ljust(size, b"\0")
        return size


@pytest.mark.parametrize(
    "failure", ["detail", "short", "list", "capacity", "partial", "empty", "unterminated", "before", "after"]
)
def test_incomplete_sample_defers_hook_until_retry(
    failure: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, app: FastAPI, tmux: FakeTmux
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    lock(FIRST).parent.mkdir(parents=True)
    for cid in (FIRST, SECOND):
        lock(cid).touch()
        log(cid).parent.mkdir(parents=True)
        log(cid).touch()
    with closing(sqlite3.connect(default_home() / "conversation_summaries.db")) as db:
        db.execute("CREATE TABLE conversation_summaries(conversation_id TEXT PRIMARY KEY, title TEXT)")
        db.executemany("INSERT INTO conversation_summaries VALUES (?,?)", [(FIRST, "Wrong"), (SECOND, "Retry")])
        db.commit()

    kernel = lp.LibProc.__new__(lp.LibProc)
    sample = Sample(failure)
    monkeypatch.setattr(kernel, "c", sample, raising=False)
    identity = (1, "agy", 123.0)
    bsd = Mock(return_value=identity)
    if failure in ("before", "after"):
        bsd.side_effect = [None] if failure == "before" else [identity, None]
    monkeypatch.setattr(kernel, "bsd", bsd)
    monkeypatch.setattr(pane_files, "libproc", lambda: kernel)
    plugin = AgyProcesses(default_home(), Path("/proc"), "agy", "antigravity")
    svc = app.state.sessions
    monitor = app.state.monitor
    monitor.processes = AgentProcesses([plugin])
    sid = svc.create(CreateSession(runtime=plugin.runtime, cwd=str(tmp_path))).id
    pane = tmux.pane(svc.record(sid).pane)
    pane.info = replace(pane.info, pid=123)
    live = svc.live_of(sid)
    live.hook_transcript = str(log(FIRST))
    original = Path.is_dir
    monkeypatch.setattr(Path, "is_dir", lambda p: p != Path("/proc") and original(p))
    monitor.tick()
    assert live.transcript is None and live.title is None
    assert svc.record(sid).agent_id is None
    assert live.hook_transcript == str(log(FIRST))
    assert sample.lists == (0 if failure == "before" else 1)

    sample.failure = ""
    bsd.side_effect = None
    monitor.tick()
    assert live.transcript == str(log(SECOND)) and live.title == "Retry"
    assert svc.record(sid).agent_id == SECOND
    assert live.hook_transcript is None


def test_strict_sampling_is_opt_in_and_distinguishes_no_vnodes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    kernel = lp.LibProc.__new__(lp.LibProc)
    sample = Sample("detail")
    monkeypatch.setattr(kernel, "c", sample, raising=False)
    assert kernel.open_files(123) == [str(lock(FIRST))]
    assert kernel.open_files(123, strict=True) is None
    sample.failure = "no-vnodes"
    assert kernel.open_files(123, strict=True) == []
