"""Synthetic process evidence only. No real agent, process tree or user files."""

import os
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi import FastAPI

from muxtower.agents import agy_processes
from muxtower.agents.account_models import AccountBinding
from muxtower.agents.agy_files import default_home
from muxtower.agents.agy_processes import AgyProcesses
from muxtower.agents.plugins import process_plugins
from muxtower.agents.processes import AgentProcesses
from muxtower.infra import pane_files
from muxtower.infra.pane_reads import process_snapshot
from muxtower.runtimes.spec import builtin_spec
from muxtower.sessions.models import CreateSession
from tests.fakes import FakeTmux

FIRST = "11111111-2222-4333-8444-555555555555"
SECOND = "22222222-2222-4333-8444-555555555555"


def log(cid: str) -> Path:
    return default_home() / "brain" / cid / ".system_generated/logs/transcript.jsonl"


def lock(cid: str) -> Path:
    return default_home() / "presence" / f"{cid}.lock"


@pytest.fixture
def reader(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AgyProcesses:
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = tmp_path / "proc/123"
    (folder / "fd").mkdir(parents=True)
    (folder / "exe").symlink_to("/bin/agy")
    (folder / "stat").write_text("123 (agy) S " + "0 " * 18 + "12345")
    lock(FIRST).parent.mkdir(parents=True)
    for cid in (FIRST, SECOND):
        lock(cid).touch()
        log(cid).parent.mkdir(parents=True)
        log(cid).touch()
    return AgyProcesses(default_home(), tmp_path / "proc", "agy", "antigravity")


def test_registry_without_cli_or_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    config = builtin_spec("antigravity").model_copy(update={"name": "example", "processes": "agy"})
    processes = AgentProcesses(process_plugins({"example": config}, lambda _: False))
    plugin = processes.scoped["example"]
    assert isinstance(plugin, AgyProcesses) and plugin.home == default_home()
    sample = Mock(side_effect=AssertionError)
    monkeypatch.setattr(agy_processes, "pane_files", sample)
    assert plugin.transcript(1) is None
    default_home().joinpath("presence").mkdir(parents=True)
    assert processes.transcript(1) is processes.transcript_for(FIRST) is processes.name(1) is None
    sample.assert_not_called()


def test_one_observation_and_read_only_title(reader: AgyProcesses, monkeypatch: pytest.MonkeyPatch) -> None:
    fd = reader.proc / "123/fd/8"
    db = reader.home / "conversation_summaries.db"
    with closing(sqlite3.connect(db)) as c:
        c.execute("CREATE TABLE conversation_summaries(conversation_id TEXT PRIMARY KEY, title TEXT)")
        c.execute("INSERT INTO conversation_summaries VALUES (?,?)", (FIRST, "Launch plan"))
        c.commit()
    before = db.stat()
    sample = Mock(wraps=pane_files.pane_files)
    monkeypatch.setattr(agy_processes, "pane_files", sample)
    with process_snapshot():
        assert reader.transcript(123) is None
        fd.symlink_to(lock(FIRST))
        assert reader.name(123) is None
    with process_snapshot():
        assert reader.transcript(123) == str(log(FIRST))
        fd.unlink()
        fd.symlink_to(lock(SECOND))
        assert reader.name(123) == "Launch plan"
    assert sample.call_count == 2
    assert reader.transcript(123) == str(log(SECOND))
    assert reader.name(123) is None
    assert db.stat().st_mtime_ns == before.st_mtime_ns
    assert list(reader.home.glob("*.db*")) == [db]
    fd.unlink()
    assert reader.transcript(123) is None


def test_refuse_helpers_wrong_executable_multiple_locks_and_private_only(reader: AgyProcesses) -> None:
    folder = reader.proc / "123"
    other = reader.proc / "456/fd"
    other.mkdir(parents=True)
    (other / "8").symlink_to(lock(FIRST))
    (folder / "fd/5").symlink_to(reader.home / "other" / lock(FIRST).name)
    assert reader.transcript(123) is None
    (folder / "fd/6").symlink_to(lock(FIRST))
    (folder / "fd/7").symlink_to(lock(SECOND))
    assert reader.transcript(123) is None and not reader.accepts_hint(123)
    (folder / "fd/7").unlink()
    log(FIRST).rename(log(FIRST).with_name("transcript_full.jsonl"))
    assert reader.transcript(123) is None and not reader.accepts_hint(123)
    assert reader.transcript_for("../" + SECOND) is None
    log(FIRST).touch()
    (folder / "exe").unlink()
    (folder / "exe").symlink_to("/bin/helper")
    assert reader.transcript(123) is None


def test_mac_kernel_sample_rechecks_start(reader: AgyProcesses, monkeypatch: pytest.MonkeyPatch) -> None:
    original = (1, "agy", 123.0)
    kernel = SimpleNamespace(
        bsd=Mock(side_effect=[original] * 3 + [(1, "agy", 124.0)]), open_files=Mock(return_value=[str(lock(FIRST))])
    )
    monkeypatch.setattr(pane_files, "libproc", lambda: kernel)
    monkeypatch.setattr(Path, "is_dir", lambda path: path != Path("/proc") and path.exists())
    reader.proc = Path("/proc")
    assert reader.transcript(123) == str(log(FIRST))
    assert reader.transcript(123) is None


def test_monitor_switch_hook_fallback_and_account_isolation(
    reader: AgyProcesses, app: FastAPI, tmux: FakeTmux, tmp_path: Path
) -> None:
    svc = app.state.sessions
    monitor = app.state.monitor
    monitor.processes = app.state.directory.processes = AgentProcesses([reader])
    sid = svc.create(CreateSession(runtime=reader.runtime, cwd=str(tmp_path))).id
    pane = tmux.pane(svc.record(sid).pane)
    pane.info = replace(pane.info, pid=123)
    live = svc.live_of(sid)
    log(FIRST).unlink()
    live.hook_transcript = str(log(FIRST))
    monitor.tick()
    assert live.transcript is None
    log(FIRST).touch()
    monitor.tick()
    assert live.transcript == str(log(FIRST))
    with patch.object(pane_files, "_descriptors", side_effect=FileNotFoundError):
        monitor.tick()
        assert live.transcript is None and live.hook_transcript == str(log(FIRST))
    monitor.tick()
    assert live.transcript == str(log(FIRST))
    before = svc.get(sid).updated_at
    fd = reader.proc / "123/fd/8"
    fd.symlink_to(lock(SECOND))
    monitor.tick()
    assert live.transcript == str(log(SECOND)) and svc.record(sid).agent_id == SECOND
    assert svc.get(sid).updated_at == before
    assert app.state.directory.interrupted_transcript(sid) == str(log(SECOND))
    fd.unlink()
    monitor.tick()
    assert live.transcript is None
    fd.symlink_to(lock(FIRST))
    (fd.parent / "9").symlink_to(lock(SECOND))
    live.hook_transcript = str(log(FIRST))
    monitor.tick()
    assert live.transcript is None
    (fd.parent / "9").unlink()
    record = svc.record(sid)
    record.account = AccountBinding(runtime=reader.runtime, id="other", label="Other", root=tmp_path / "other")
    svc.repo.upsert(record)
    monitor.tick()
    assert live.transcript is None
    assert app.state.directory.interrupted_transcript(sid) is None
    assert pane.sent == []


def test_no_plugin_still_rechecks_event_on_every_tick(reader: AgyProcesses, app: FastAPI, tmp_path: Path) -> None:
    monitor = app.state.monitor
    monitor.processes = None
    svc = app.state.sessions
    sid = svc.create(CreateSession(runtime=reader.runtime, cwd=str(tmp_path))).id
    live = svc.live_of(sid)
    live.hook_transcript = str(log(FIRST))
    monitor.tick()
    assert live.transcript == str(log(FIRST))
    log(FIRST).unlink()
    log(FIRST).symlink_to(log(SECOND))
    monitor.tick()
    assert live.transcript is None


def test_replaced_linux_process_rejected(reader: AgyProcesses, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = reader.proc / "123"
    (folder / "fd/4").symlink_to(lock(FIRST))
    real = os.readlink

    def changed(path: str) -> str:
        value = real(path)
        if Path(path).name == "4":
            (folder / "stat").write_text("123 (agy) S " + "0 " * 18 + "54321")
        return value

    monkeypatch.setattr(os, "readlink", changed)
    assert reader.transcript(123) is None


@pytest.mark.parametrize("wrapper", ["agy-headless", "/opt/bin/agy-headless"])
def test_wrapper_exec_and_descriptor_churn(reader: AgyProcesses, wrapper: str, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = AgyProcesses(reader.home, reader.proc, wrapper, reader.runtime)
    fd = reader.proc / "123/fd/9"
    fd.symlink_to(lock(FIRST))
    assert plugin.transcript(123) == str(log(FIRST))
    assert AgyProcesses(reader.home, reader.proc, "other-headless", reader.runtime).transcript(123) is None
    real = os.readlink
    failures = 1

    def changed(path: str) -> str:
        nonlocal failures
        if Path(path) == fd and failures:
            failures -= 1
            raise FileNotFoundError
        return real(path)

    monkeypatch.setattr(os, "readlink", changed)
    assert plugin.transcript(123) == str(log(FIRST)) and failures == 0
    failures = 2
    with process_snapshot():
        assert plugin.transcript(123) is None
        assert plugin.accepts_hint(123) is None
    fd.unlink()
    assert plugin.accepts_hint(123) is True
