"""Session activity survives recovery without treating a fresh screen as a new turn."""

import json
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from muxtower.hooks.events import HookEvent
from muxtower.hooks.linked import LinkedEvent, LinkedKind
from muxtower.hooks.ports import HOOK_TOKEN_ENV
from muxtower.sessions import monitor
from muxtower.sessions.models import CreateSession
from muxtower.sessions.service import SessionService
from tests import screens
from tests.fakes import FakeTmux
from tests.test_codex import THREAD
from tests.test_codex_hooks import bound_rollout

OLD = datetime(2024, 1, 1, tzinfo=UTC)
RECENT = datetime(2024, 2, 1, tzinfo=UTC)


def _create(app: FastAPI, cwd: Path, name: str, runtime: str = "codex") -> str:
    sessions: SessionService = app.state.sessions
    sid = sessions.create(CreateSession(runtime=runtime, cwd=str(cwd), name=name)).id
    with app.state.sessions.repo.db.connect() as conn:
        conn.execute("UPDATE sessions SET created_at = ? WHERE id = ?", (OLD.isoformat(), sid))
    return sid


def test_restart_order(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> None:
    app = make_app()
    ids = []
    for name, at in (("recent", RECENT), ("old", OLD)):
        sid = _create(app, tmp_path, name)
        ids.append(sid)
        app.state.directory.marks.finished(sid, at)
    app.state.directory.marks.seen(ids[1], RECENT)
    fresh = make_app()
    fresh.state.monitor.tick()
    assert [fresh.state.sessions.get(s).updated_at for s in ids] == [RECENT, OLD]
    tmux.panes.clear()
    tmux.servers["muxtower"] = None
    reboot = make_app()
    reboot.state.monitor.tick()
    assert [reboot.state.sessions.get(s).updated_at for s in ids] == [RECENT, OLD]
    assert [s.updated_at for s in reboot.state.recovery.recover(ids)] == [RECENT, OLD]
    reboot.state.monitor.tick()
    assert [reboot.state.sessions.get(s).updated_at for s in ids] == [RECENT, OLD]
    assert [reboot.state.directory.get(s).unread for s in ids] == [True, False]
    assert all(not pane.sent for pane in tmux.panes.values())


def test_existing_waits_keep_their_order_without_poll_writes(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    sessions = app.state.sessions
    ids = []
    for name, at in (("later", RECENT), ("first", OLD)):
        sid = _create(app, tmp_path, name)
        ids.append(sid)
        sessions.repo.screen_activity(sid, at)
        pane = tmux.pane(sessions.record(sid).pane)
        pane.info = replace(pane.info, activity=1_800_000_000)
        pane.screen = screens.CODEX_TRUST
    fresh = make_app()
    sessions = fresh.state.sessions
    statements: list[str] = []
    with sessions.repo.db.connect() as conn:
        conn.set_trace_callback(statements.append)
    assert set(fresh.state.monitor.tick().attention) == set(ids)
    for _ in range(3):
        for pane in tmux.panes.values():
            pane.screen += "\n"
        fresh.state.monitor.tick()
        assert all(s.needs_attention for s in sessions.list())
        assert [sessions.get(s).updated_at for s in ids] == [RECENT, OLD]
    conn.set_trace_callback(None)
    assert not any("UPDATE sessions SET" in sql for sql in statements)
    pane = tmux.pane(sessions.record(ids[1]).pane)
    pane.screen = screens.CODEX_IDLE
    fresh.state.monitor._captured.clear()
    fresh.state.monitor.tick()
    idle = sessions.get(ids[1])
    assert not idle.needs_attention and idle.updated_at > RECENT
    pane.screen = screens.CODEX_TRUST
    fresh.state.monitor._captured.clear()
    assert fresh.state.monitor.tick().attention == [ids[1]]
    waiting = sessions.get(ids[1])
    assert waiting.needs_attention and waiting.updated_at > idle.updated_at
    again = make_app()
    again.state.monitor.tick()
    assert again.state.sessions.get(ids[1]).updated_at == waiting.updated_at


def test_passive_events_and_link_resync_are_not_new_activity(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    sessions = app.state.sessions
    sid = _create(app, tmp_path, "linked")
    token = tmux.pane(sessions.record(sid).pane).env[HOOK_TOKEN_ENV]
    event = partial(HookEvent, session_id=THREAD, transcript_path=str(bound_rollout(app, sid, tmp_path)))
    sessions.apply_hook(sid, token, event(hook_event_name="SessionStart", source="resume"))
    sessions.apply_hook(sid, token, event(hook_event_name="Notification", notification_type="idle_prompt"))
    sessions.apply_linked(sid, LinkedEvent(LinkedKind.TURN_STARTED), resync=True)
    sessions.apply_linked(sid, None)
    assert sessions.get(sid).updated_at == OLD
    sessions.apply_hook(sid, token, event(hook_event_name="UserPromptSubmit"))
    started = sessions.get(sid).updated_at
    assert started > OLD
    sessions.apply_hook(sid, token, event(hook_event_name="Stop", last_assistant_message="Done"))
    stopped = sessions.get(sid).updated_at
    sessions.live.clear()
    assert sessions.get(sid).updated_at == stopped > started
    sessions.apply_linked(sid, LinkedEvent(LinkedKind.TURN_STARTED))
    assert sessions.get(sid).updated_at > stopped


def test_file_hook_replay_and_first_busy_screen(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make_app()
    sessions = app.state.sessions
    sid = _create(app, tmp_path, "local", "antigravity")
    pane = tmux.pane(sessions.record(sid).pane)
    app.state.monitor.tick()
    # An empty startup screen becoming busy is the first classification, not yet a new turn.
    pane.screen = "esc to cancel"
    app.state.monitor.tick()
    assert sessions.get(sid).state == "busy"
    assert sessions.get(sid).updated_at == OLD
    events = sessions.hook_files / f"{sid}.events"
    events.write_text(
        "".join(
            json.dumps({"event": "PreInvocation", "ts": t}) + "\n" for t in (True, OLD.timestamp() - 1, "bad", 10**100)
        )
    )
    app.state.monitor.tick()
    assert sessions.get(sid).updated_at == OLD
    with sessions.repo.db.connect() as conn:
        assert conn.execute("SELECT activity_at FROM sessions WHERE id = ?", (sid,)).fetchone()[0] is None

    # The event arrived after the tick started but before the read.
    clock = SimpleNamespace(monotonic=time.monotonic, perf_counter=time.perf_counter, time=OLD.timestamp)
    monkeypatch.setattr(monitor, "time", clock)
    with events.open("a") as stream:
        stream.write(json.dumps({"event": "Stop", "ts": RECENT.timestamp()}) + "\n")
    app.state.monitor.tick()
    assert sessions.get(sid).updated_at == RECENT
    restarted = make_app()
    restarted.state.monitor.tick()
    assert restarted.state.sessions.get(sid).updated_at == RECENT


def test_adopted_activity_predating_discovery_survives_recovery(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    pane = tmux.add_pane("default", "project", "codex", str(tmp_path))
    pane.info = replace(pane.info, activity=int(OLD.timestamp()))
    app = make_app()
    app.state.monitor.tick()
    (record,) = app.state.sessions.repo.list()
    record.agent_id = "11111111-2222-4333-8444-555555555555"
    app.state.sessions.repo.upsert(record)
    tmux.panes.clear()
    tmux.servers["default"] = None
    fresh = make_app()
    fresh.state.monitor.tick()
    (recovered,) = fresh.state.recovery.recover([record.id])
    assert recovered.updated_at == OLD
    fresh.state.monitor.tick()
    assert fresh.state.sessions.get(record.id).updated_at == OLD


def test_contended_panes_retry_screen_and_file_cursor_together(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    sessions = app.state.sessions
    loop = app.state.monitor
    screen = _create(app, tmp_path, "screen")
    local = _create(app, tmp_path, "events", "antigravity")
    other = _create(app, tmp_path, "other")
    pane = tmux.pane(sessions.record(screen).pane)
    pane.screen = screens.CODEX_IDLE
    loop.tick()
    pane.info = replace(pane.info, activity=1)
    pane.screen = screens.CODEX_TRUST
    tmux.pane(sessions.record(other).pane).screen = screens.CODEX_TRUST
    file = sessions.hook_files / f"{local}.events"
    file.write_text(json.dumps({"event": "PreInvocation", "ts": RECENT.timestamp()}) + "\n")
    live, writer = sessions.live_of(screen), sessions.live_of(local)
    previous = live.screen
    loop._captured.clear()
    with ThreadPoolExecutor(max_workers=1) as pool, live.writing, writer.writing:
        result = pool.submit(loop.tick).result(timeout=5)
        assert result.attention == [other]
        assert live.screen is previous and writer.event_offset == 0
        assert live.updated_at is None and writer.hook is None
    assert loop.tick().attention == [screen]
    assert sessions.get(screen).updated_at > RECENT
    assert writer.event_offset == file.stat().st_size
    assert sessions.get(local).updated_at == RECENT
    assert loop.tick().attention == []


def test_conflicting_reopen_advances_only_an_explicit_archive_resume(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path
) -> None:
    sessions = app.state.sessions
    sid = _create(app, tmp_path, "again")
    record = sessions.record(sid)
    runtime = sessions.runtime_of(record)
    tmux.panes.clear()
    record.interrupted_at = RECENT
    sessions.repo.upsert(record)
    sessions.repo.screen_activity(sid, RECENT)  # newer than the record the launch holds
    restored = sessions.launch(runtime, record.cwd, [], None, hooks=True, again=record)
    assert sessions.get(sid).updated_at == restored.updated_at == RECENT
    tmux.panes.clear()
    record.interrupted_at = None
    opened = sessions.launch(runtime, record.cwd, [], None, hooks=True, again=record)
    assert sessions.get(sid).updated_at == opened.updated_at > RECENT


def test_new_file_activity_publishes_even_while_still_busy(app: FastAPI, tmp_path: Path) -> None:
    sessions = app.state.sessions
    sid = _create(app, tmp_path, "busy", "antigravity")
    path = sessions.hook_files / f"{sid}.events"

    def report(at: datetime) -> bool:
        with path.open("a") as stream:
            stream.write(json.dumps({"event": "PreToolUse", "ts": at.timestamp()}) + "\n")
        result = app.state.monitor.tick()
        assert sessions.get(sid).state == "busy"
        assert not result.attention
        return bool(result.sessions_changed)

    earlier = OLD.replace(day=2)
    assert report(earlier)
    assert sessions.get(sid).updated_at == earlier
    assert report(RECENT)
    assert sessions.get(sid).updated_at == RECENT
    assert not report(RECENT)
    assert not report(earlier)
    assert sessions.get(sid).updated_at == RECENT
