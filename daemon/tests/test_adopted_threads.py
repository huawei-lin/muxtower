"""Only an attachment guard survives on an adopted pane, and only for its lifetime."""

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.agents.codex.processes import CodexProcesses
from muxtower.errors import Conflict
from tests import screens
from tests.fakes import FakeTmux
from tests.test_codex import rec
from tests.test_pane_threads import SIDE


@pytest.mark.parametrize("tick_first", [False, True])
def test_adopted_guard_expires_with_pane(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tick_first: bool
) -> None:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    proc = tmp_path / "proc"
    fd = proc / "123" / "fd" / "3"
    fd.parent.mkdir(parents=True)
    side = tmp_path / "sessions" / f"rollout-example-{SIDE}.jsonl"
    side.parent.mkdir()
    side.write_text(rec("session_meta", id=SIDE, attached_thread=True))
    fd.symlink_to(side)
    pane = tmux.add_pane("default", "work", "codex")
    pane.info = replace(pane.info, pid=123)
    pane.screen = screens.CODEX_COMMAND

    def restart(*, tick: bool = True) -> FastAPI:
        app = make_app()
        app.state.monitor.processes = CodexProcesses(tmp_path, proc, binary="codex")
        app.state.sessions.account_readers.proc = proc
        if tick:
            app.state.monitor.tick()
        return app

    app = restart()
    repo = app.state.sessions.repo
    (record,) = repo.list()
    assert record.hook_token_hash is None and app.state.sessions.live_of(record.id).multiple_threads
    fd.unlink()
    raw = json.loads(repo.load_hook_state(record.id))
    raw.update(last_message="unverified", state="busy", main_thread=SIDE)
    repo.save_hook_state(record.id, json.dumps(raw), None)
    restored = restart(tick=tick_first)
    live = restored.state.sessions.live_of(record.id)
    assert live.hook is None and live.last_message is None and live.main_thread is None
    if tick_first:
        assert live.multiple_threads
    else:
        # tmux reports an unreadable pid as zero. That cannot disprove the saved guard.
        pane.info = replace(pane.info, pid=0)
        with pytest.raises(Conflict, match="Terminal"):
            restored.state.approvals.approve(record.id, None)
        assert not pane.sent
        pane.info = replace(pane.info, pid=123)
    with pytest.raises(Conflict, match="Terminal"):
        restored.state.approvals.approve(record.id, None)
    assert live.multiple_threads and not pane.sent
    pane.info = replace(pane.info, pid=456)
    replacement = restart()
    assert not replacement.state.sessions.live_of(record.id).multiple_threads
    assert replacement.state.sessions.get(record.id).last_message is None


def test_unknown_pid_without_saved_guard_does_not_block_an_ordinary_pane(app: FastAPI, tmux: FakeTmux) -> None:
    pane = tmux.add_pane("default", "work", "codex")
    pane.screen = screens.CODEX_COMMAND
    assert pane.info.pid == 0
    app.state.monitor.tick()
    (record,) = app.state.sessions.repo.list()
    app.state.approvals.approve(record.id, None)
    assert pane.sent == [("key", "Enter")]
