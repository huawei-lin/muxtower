"""Reconciliation during startup and rollback."""

from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.sessions.models import CreateSession
from muxtower.terminal.ports import PaneInfo, PaneRef
from tests.fakes import FakeTmux
from tests.test_recovery import SOCKET, _start


@pytest.fixture(autouse=True)
def isolated_homes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "other"))


@pytest.mark.parametrize("visible", [False, True])
def test_startup_owns_its_failure_until_rollback(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, visible: bool
) -> None:
    from muxtower.errors import Conflict

    def failed(ref: PaneRef) -> str:
        [record] = app.state.sessions.repo.list()
        tmux.die(ref, signal=9)
        if not visible:
            del tmux.panes[(ref.socket, ref.pane_id)]
        app.state.monitor.tick()
        assert app.state.sessions.repo.get(record.id).interrupted_at is None
        assert record.id in app.state.monitor._deferred
        if visible:
            assert tmux.pane(ref).info.dead
            del tmux.panes[(ref.socket, ref.pane_id)]
        return "startup failed"

    monkeypatch.setattr(tmux, "started", failed)
    with pytest.raises(Conflict, match="startup failed"):
        app.state.sessions.create(CreateSession(runtime="codex", cwd=str(tmp_path)))
    assert not app.state.sessions.repo.list()


def test_launch_overlapping_direct_exit_check_defers_cleanup(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid, pid = _start(app, tmux, tmp_path, "worker")
    ref = PaneRef(SOCKET, pid)
    tmux.die(ref, signal=9)
    inspect = tmux.pane_info

    def overlapping(target: PaneRef) -> PaneInfo | None:
        monkeypatch.setattr(tmux, "pane_info", inspect)
        _start(app, tmux, tmp_path, "another")
        return inspect(target)

    monkeypatch.setattr(tmux, "pane_info", overlapping)
    app.state.monitor.tick()
    assert tmux.pane(ref).info.dead and sid in app.state.monitor._deferred
    assert not app.state.sessions.repo.get(sid).interrupted_at
    app.state.monitor.tick()
    assert app.state.sessions.repo.get(sid).interrupted_at
    assert len(tmux.panes) == 1 and len(app.state.sessions.repo.list()) == 2
