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


def test_adopt_false_skips_external_panes_and_releases_prior_adopted_without_killing_pane(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path
) -> None:
    from muxtower.runtimes.spec import Runtime, RuntimeConfig
    from muxtower.sessions.ports import SessionSource

    # Register a custom `shell` runtime with adopt=True first, adopt an external bash pane,
    # then switch it to adopt=False and verify the adopted session is released while its pane stays alive
    # and a manually launched `shell` session remains tracked.
    shell_on = Runtime(config=RuntimeConfig(name="shell", binary="bash", adopt=True), source="test")
    app.state.sessions.runtimes["shell"] = shell_on

    ext = tmux.new_session(SOCKET, "bg-watcher", str(tmp_path), ["bash"], {}, 120, 40)
    app.state.monitor.tick()
    adopted = [r for r in app.state.sessions.repo.list() if r.source == SessionSource.ADOPTED]
    assert len(adopted) == 1 and adopted[0].pane == ext

    app.state.sessions.runtimes["shell"] = Runtime(
        config=RuntimeConfig(name="shell", binary="bash", adopt=False), source="test"
    )
    launched_view = app.state.sessions.create(CreateSession(runtime="shell", cwd=str(tmp_path)))
    ext2 = tmux.new_session(SOCKET, "bg-sync", str(tmp_path), ["bash"], {}, 120, 40)

    app.state.monitor.tick()
    remaining = app.state.sessions.repo.list()
    assert [r.id for r in remaining] == [launched_view.id]
    assert remaining[0].source == SessionSource.LAUNCHED
    # Neither background bash pane was killed or modified.
    assert (ext.socket, ext.pane_id) in tmux.panes
    assert (ext2.socket, ext2.pane_id) in tmux.panes


def test_adopted_pane_moved_into_launched_session_is_released_without_killing_pane(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path
) -> None:
    from muxtower.sessions.ports import SessionSource

    sid, _ = _start(app, tmux, tmp_path, "owner")
    owner = app.state.sessions.repo.get(sid)
    assert owner is not None

    ext = tmux.new_session(SOCKET, "side-helper", str(tmp_path), ["codex"], {}, 120, 40)
    app.state.monitor.tick()
    adopted = [r for r in app.state.sessions.repo.list() if r.source == SessionSource.ADOPTED]
    assert len(adopted) == 1 and adopted[0].pane == ext

    # Simulate `tmux move-window` moving the adopted pane into the launched mxt-* session.
    from dataclasses import replace

    pane = tmux.pane(ext)
    pane.info = replace(pane.info, session_name=owner.tmux_session)

    app.state.monitor.tick()
    assert [r.id for r in app.state.sessions.repo.list()] == [sid]
    assert (ext.socket, ext.pane_id) in tmux.panes

    # Subsequent tick must not re-adopt the extra pane inside the launched mxt-* session.
    app.state.monitor.tick()
    assert [r.id for r in app.state.sessions.repo.list()] == [sid]
