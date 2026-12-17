"""Crashes of an agent in a pane retained by tmux, including failures during recovery."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.sessions.models import CreateSession
from muxtower.sessions.ports import SessionSource
from muxtower.terminal.ports import PaneInfo, PaneRef
from tests.fakes import FakeTmux
from tests.test_recovery import AGENT, SOCKET, _start


@pytest.fixture(autouse=True)
def isolated_homes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "other"))


@pytest.mark.parametrize("runtime", ["claude-code", "codex", "antigravity", "opencode"])
@pytest.mark.parametrize(("status", "signal"), [(None, 9), (1, None)])
def test_abnormal_exit_keeps_session_interrupted_and_cleans_dead_pane(
    make_app: Callable[..., FastAPI],
    tmux: FakeTmux,
    tmp_path: Path,
    runtime: str,
    status: int | None,
    signal: int | None,
) -> None:
    app = make_app()
    made = app.state.sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path), name="worker"))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == made.tmux_session)
    pane_ref = PaneRef(SOCKET, pane.info.pane_id)
    record = app.state.sessions.repo.get(made.id)
    record.agent_id = AGENT
    app.state.sessions.repo.upsert(record)
    app.state.monitor.tick()
    assert pane_ref in tmux.kept_failed

    tmux.die(pane_ref, status=status, signal=signal)
    app.state.monitor.tick()
    record = app.state.sessions.repo.get(made.id)
    assert record is not None and record.interrupted_at is not None and record.agent_id == AGENT
    assert (SOCKET, pane.info.pane_id) not in tmux.panes  # dead pane cleaned up
    assert [s.id for s in app.state.recovery.interrupted()] == [made.id]

    (resumed,) = app.state.recovery.recover([made.id])
    assert resumed.id == made.id and resumed.interrupted_at is None
    restarted = next(p for p in tmux.panes.values() if p.info.session_name == resumed.tmux_session)
    assert AGENT in restarted.argv


def test_clean_dead_pane_and_non_resumable_nonzero_exit_forget_while_signal_keeps(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    runtimes = tmp_path / "config" / "runtimes"
    runtimes.mkdir(parents=True)
    (runtimes / "shell.toml").write_text('name = "shell"\nbinary = "sh"\n')
    app = make_app(config_dir=tmp_path / "config")
    clean, clean_pane = _start(app, tmux, tmp_path, "clean")
    shell_err = app.state.sessions.create(CreateSession(runtime="shell", cwd=str(tmp_path), name="sh-err"))
    shell_err_pane = next(p.info.pane_id for p in tmux.panes.values() if p.info.session_name == shell_err.tmux_session)
    shell_sig = app.state.sessions.create(CreateSession(runtime="shell", cwd=str(tmp_path), name="sh-sig"))
    shell_sig_pane = next(p.info.pane_id for p in tmux.panes.values() if p.info.session_name == shell_sig.tmux_session)
    app.state.monitor.tick()

    tmux.die(PaneRef(SOCKET, clean_pane), status=0)
    tmux.die(PaneRef(SOCKET, shell_err_pane), status=1)
    tmux.die(PaneRef(SOCKET, shell_sig_pane), signal=9)
    app.state.monitor.tick()

    assert app.state.sessions.repo.get(clean) is None
    assert app.state.sessions.repo.get(shell_err.id) is None
    kept = app.state.sessions.repo.get(shell_sig.id)
    assert kept is not None and kept.interrupted_at is not None
    assert tmux.panes == {}


def test_adopted_dead_pane_is_never_killed_and_kept_only_when_resumable(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    known = tmux.add_pane("default", "known", "claude", str(tmp_path))
    unknown = tmux.add_pane("default", "unknown", "claude", str(tmp_path))
    app.state.monitor.tick()
    assert tmux.kept_failed == []  # never alters window options on adopted panes
    adopted = {r.tmux_session: r for r in app.state.sessions.repo.list() if r.source == SessionSource.ADOPTED}
    app.state.sessions.know_agent(adopted["known"], f"/x/{AGENT}.jsonl")

    tmux.die(PaneRef("default", known.info.pane_id), signal=9)
    tmux.die(PaneRef("default", unknown.info.pane_id), signal=9)
    app.state.monitor.tick()
    app.state.monitor.tick()  # dead panes must never be re-adopted on later ticks

    left = {r.tmux_session: r for r in app.state.sessions.repo.list()}
    assert list(left) == ["known"] and left["known"].interrupted_at is not None
    assert ("default", known.info.pane_id) in tmux.panes  # adopted panes are left for the user
    assert ("default", unknown.info.pane_id) in tmux.panes


def test_keep_failed_is_applied_once_per_running_launched_pane(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    _, pane_id = _start(app, tmux, tmp_path, "worker")
    app.state.monitor.tick()
    app.state.monitor.tick()
    app.state.monitor.tick()
    assert tmux.kept_failed == [PaneRef(SOCKET, pane_id)]


def test_resumed_archive_that_crashes_early_returns_to_archive(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "claude"
    (home / "projects" / "-w").mkdir(parents=True)
    (home / "sessions").mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    transcript = home / "projects" / "-w" / f"{AGENT}.jsonl"
    transcript.write_text('{"type":"user","message":{"role":"user","content":"hi"}}\n')

    app = make_app()
    session_id, _ = _start(app, tmux, tmp_path, "worker")
    app.state.sessions.know_agent(app.state.sessions.repo.get(session_id), str(transcript))
    app.state.archiver.archive(session_id)
    started = app.state.recovery.resume(session_id)
    app.state.monitor.tick()
    pane = next(p for p in tmux.panes.values() if p.info.session_name == started.tmux_session)
    tmux.die(PaneRef(SOCKET, pane.info.pane_id), status=1)
    app.state.monitor.tick()
    assert app.state.sessions.repo.get(session_id) is None
    assert app.state.archiver.archive_store.record(session_id) is not None
    assert tmux.panes == {}


@pytest.mark.parametrize("replacement", ["respawn", "server", "unmarked"])
def test_dead_listing_cannot_remove_a_replacement(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, replacement: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid, pid = _start(app, tmux, tmp_path, "worker")
    ref = PaneRef(SOCKET, pid)
    tmux.die(ref, signal=9)
    pane = tmux.pane(ref)
    inspect = tmux.pane_info

    def changed(target: PaneRef) -> PaneInfo | None:
        if replacement == "respawn":
            pane.info = replace(pane.info, dead=False, pid=123)
        elif replacement == "server":
            tmux.servers[SOCKET] = "9:99"  # even the same pane id, name and marks are insufficient
        else:
            pane.tmux_env.clear()
        return inspect(target)

    monkeypatch.setattr(tmux, "pane_info", changed)
    app.state.monitor.tick()
    app.state.monitor.tick()
    assert tmux.pane(ref) is pane
    record = app.state.sessions.repo.get(sid)
    assert bool(record.interrupted_at) == (replacement != "respawn")
    if record.interrupted_at:
        app.state.archiver.archive(sid)
        assert tmux.pane(ref) is pane  # archive cannot kill a replacement either


def test_a_crash_during_recovery_keeps_the_history_and_does_not_loop(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    from tests.test_codex import ROLLOUT, THREAD

    day = tmp_path / "codex" / "sessions"
    day.mkdir(parents=True)
    transcript = day / f"rollout-example-{THREAD}.jsonl"
    transcript.write_text(ROLLOUT)
    app = make_app()
    sessions = app.state.sessions
    sid = sessions.create(CreateSession(runtime="codex", cwd=str(tmp_path))).id
    first = sessions.repo.get(sid)
    sessions.live_of(sid).hook_transcript = str(transcript)  # crash before the first tick
    tmux.unlisted.add(first.pane.pane_id)
    tmux.die(first.pane, signal=9)
    app.state.monitor.tick()
    assert sessions.repo.get(sid).interrupted_at
    recovery = app.state.recovery
    recovery.settings.mode = "auto"
    assert recovery.check() == 0
    second = sessions.repo.get(sid)
    assert not second.interrupted_at and second.pane != first.pane
    tmux.die(second.pane, status=1)
    app.state.monitor.tick()
    assert recovery.check() == 0 and not tmux.panes
    assert sessions.repo.get(sid).interrupted_at
    assert app.state.directory.conversation(sid, 0, 100).items[0].text == "run the tests"
    assert app.state.archiver.archive(sid)
    assert sessions.repo.get(sid) is None
    assert app.state.directory.conversation(sid, 0, 100).items[0].text == "run the tests"
    assert recovery.resume(sid).id == sid
    assert THREAD in tmux.pane(sessions.repo.get(sid).pane).argv


def test_archive_completed_during_listing_wins(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid, pid = _start(app, tmux, tmp_path, "worker")
    tmux.die(PaneRef(SOCKET, pid), signal=9)
    listing = tmux.list_panes

    def archive_after_listing(socket: str) -> list[PaneInfo]:
        panes = listing(socket)
        if socket == SOCKET:
            monkeypatch.setattr(tmux, "list_panes", listing)
            app.state.archiver.archive(sid)
        return panes

    monkeypatch.setattr(tmux, "list_panes", archive_after_listing)
    app.state.monitor.tick()
    assert app.state.sessions.repo.get(sid) is None
    assert app.state.archiver.archive_store.record(sid) is not None


def test_exit_defers_while_input_is_locked(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    sid, pid = _start(app, tmux, tmp_path, "worker")
    tmux.die(PaneRef(SOCKET, pid), signal=9)
    with app.state.directory.input_lock(sid):
        app.state.monitor.tick()
        assert not app.state.sessions.repo.get(sid).interrupted_at
    app.state.monitor.tick()
    assert app.state.sessions.repo.get(sid).interrupted_at


def test_adoption_learns_the_replacement_server(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    old = tmux.add_pane("default", "old", "codex", str(tmp_path))
    app.state.monitor.tick()
    tmux.servers["default"] = "7:77"
    tmux.kill_pane(PaneRef("default", old.info.pane_id))
    new = tmux.add_pane("default", "new", "codex", str(tmp_path))
    for _ in range(3):
        app.state.monitor.tick()
        [record] = app.state.sessions.repo.list()
        assert record.pane.pane_id == new.info.pane_id
        assert record.server_id == "7:77" and not record.interrupted_at
    tmux.panes.clear()
    tmux.servers["default"] = None
    app.state.monitor.tick()
    assert not app.state.sessions.repo.list()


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
