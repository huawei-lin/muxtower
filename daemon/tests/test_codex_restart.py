"""A daemon restart loses the last hook's path. The live pane still holds its rollout open."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.agents.codex import processes
from muxtower.agents.codex.processes import CodexProcesses
from muxtower.mcp.service import ReadArgs
from muxtower.sessions.models import CreateSession
from tests.fakes import FakeTmux
from tests.test_codex import ROLLOUT, THREAD, rec

OTHER = "01a17a60-0000-7000-8000-000000000001"


def test_a_quiet_pane_recovers_its_conversation_through_a_linked_home(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "storage"
    real.mkdir()
    home = tmp_path / "home"
    home.symlink_to(real, target_is_directory=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    root = home / ".codex"
    day = root / "sessions" / "2026" / "10" / "26"
    day.mkdir(parents=True)
    path = day / f"rollout-example-{THREAD}.jsonl"
    path.write_text(ROLLOUT)
    proc = tmp_path / "proc"
    files = proc / "123" / "fd"
    files.mkdir(parents=True)
    fd = files / "3"
    fd.symlink_to(path.resolve())  # the kernel names the target, the hook names the link

    def daemon() -> FastAPI:
        app = make_app()
        # Keep the registered reader and its resolved runtime settings, with only a synthetic process tree.
        reader = next(p for p in app.state.monitor.processes.plugins if isinstance(p, CodexProcesses))
        reader.proc = proc
        app.state.monitor.processes = reader
        return app

    original = daemon()
    sid = original.state.sessions.create(CreateSession(runtime="codex", cwd=str(tmp_path))).id
    pane = next(iter(tmux.panes.values()))
    pane.info = replace(pane.info, pid=123)
    headers = {"Authorization": f"Bearer {pane.env['MUXTOWER_HOOK_TOKEN']}", "X-Muxtower-Session": sid}
    body = {"hook_event_name": "Stop", "session_id": THREAD, "transcript_path": str(path)}
    assert TestClient(original).post("/v1/hooks/codex", headers=headers, json=body).status_code == 200
    original.state.monitor.tick()
    assert original.state.sessions.repo.get(sid).agent_id == THREAD

    scans = 0
    original_files = processes.open_files

    def count_files(pids: list[int], proc: Path) -> list[str]:
        nonlocal scans
        scans += 1
        return original_files(pids, proc)

    monkeypatch.setattr(processes, "open_files", count_files)
    restarted = daemon()
    restarted.state.monitor.tick()
    assert scans == 1  # remote, transcript and title share one descriptor walk
    assert restarted.state.sessions.live_of(sid).hook_transcript is None
    assert restarted.state.directory.get(sid).capabilities.conversation
    report = restarted.state.mcp.read_session(ReadArgs(session_id=sid))
    assert "Recent conversation:" in report and "run the tests" in report

    # The saved id alone cannot keep the old thread attached once its file closes.
    fd.unlink()
    restarted.state.monitor.tick()
    assert not restarted.state.directory.get(sid).capabilities.conversation
    other = day / f"rollout-example-{OTHER}.jsonl"
    other.write_text(rec("session_meta", id=OTHER))
    fd.symlink_to(other.resolve())
    restarted.state.monitor.tick()
    assert restarted.state.sessions.repo.get(sid).agent_id == THREAD
    assert not restarted.state.directory.get(sid).capabilities.conversation
    # A different open file alone cannot undo the root verified before restart.
    body = {"hook_event_name": "SessionStart", "session_id": OTHER, "transcript_path": str(other)}
    assert TestClient(restarted).post("/v1/hooks/codex", headers=headers, json=body).status_code == 200
    restarted.state.monitor.tick()
    assert restarted.state.sessions.repo.get(sid).agent_id == OTHER


def test_rollouts_cannot_escape_the_account_home(tmp_path: Path) -> None:
    root = tmp_path / "work"
    day = root / "sessions"
    day.mkdir(parents=True)
    outside = tmp_path / "other" / "sessions" / f"rollout-example-{THREAD}.jsonl"
    outside.parent.mkdir(parents=True)
    outside.write_text(ROLLOUT)
    link = day / outside.name
    link.symlink_to(outside)
    files = tmp_path / "proc" / "123" / "fd"
    files.mkdir(parents=True)
    for index, target in enumerate((outside, link)):
        (files / str(index)).symlink_to(target)
    reader = CodexProcesses(root, tmp_path / "proc", binary="codex")
    assert reader.transcript(123) is None
    day.rename(root / "previous")
    day.symlink_to(outside.parent, target_is_directory=True)
    assert reader.transcript(123) is None  # even the whole sessions directory can point outside
