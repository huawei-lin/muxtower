"""A native attached thread uses its parent's pane, hook command and token."""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.agents.codex.processes import CodexProcesses
from muxtower.errors import Conflict
from muxtower.hooks.ports import HOOK_TOKEN_ENV
from muxtower.sessions.models import CreateSession
from tests import screens
from tests.fakes import FakeTmux
from tests.test_codex import THREAD, rec
from tests.test_codex_restart import OTHER

SIDE = "01a17a60-0000-7000-8000-000000000002"


class Pane:
    def __init__(self, make_app: Callable[..., FastAPI], tmux: FakeTmux, home: Path):
        self.home = home
        self.proc = home / "proc"
        self.fds = self.proc / "123" / "fd"
        self.fds.mkdir(parents=True)
        self.start(make_app)
        self.sid = self.sessions.create(CreateSession(runtime="codex", cwd=str(home))).id
        self.pane = next(iter(tmux.panes.values()))
        self.pane.info = replace(self.pane.info, pid=123)
        self.token = self.pane.env[HOOK_TOKEN_ENV]
        self.file(THREAD)
        self.file(SIDE, attached_thread=True, thread_source="tui_side_chat", forked_from_id=THREAD)
        self.file(OTHER, forked_from_id=THREAD)

    def start(self, make_app: Callable[..., FastAPI]) -> None:
        self.app = make_app()
        self.sessions = self.app.state.sessions
        self.monitor = self.app.state.monitor
        self.monitor.processes = CodexProcesses(self.home, self.proc, binary="codex")
        self.client = TestClient(self.app)

    def path(self, thread: str) -> Path:
        return self.home / "sessions" / f"rollout-example-{thread}.jsonl"

    def file(self, thread: str, **fields: object) -> None:
        path = self.path(thread)
        path.parent.mkdir(exist_ok=True)
        path.write_text(
            rec("session_meta", id=thread, **fields) + rec("event_msg", type="user_message", message=thread)
        )

    def hook(
        self, name: str, thread: str | None = THREAD, *, path: bool = True, status: int = 200, **body: object
    ) -> None:
        headers = {"Authorization": "Bearer " + self.token, "X-Muxtower-Session": self.sid}
        if thread and path:
            body.setdefault("transcript_path", str(self.path(thread)))
        result = self.client.post(
            "/v1/hooks/codex", headers=headers, json=dict(hook_event_name=name, session_id=thread, **body)
        )
        assert result.status_code == status

    def capture(self, text: str) -> None:
        self.pane.screen = text
        self.monitor._captured.clear()
        assert not self.monitor.tick().attention


@pytest.fixture
def pane(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Pane:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    return Pane(make_app, tmux, tmp_path)


def test_side_hooks_and_screen_never_complete_or_start_a_main_turn(pane: Pane, monkeypatch: pytest.MonkeyPatch) -> None:
    p = pane
    s = p.sessions
    (p.fds / "3").symlink_to(p.path(SIDE))
    (p.fds / "4").symlink_to(p.path(THREAD))
    p.hook("Stop", last_assistant_message="previous")
    p.hook("UserPromptSubmit")
    p.capture(screens.CODEX_WORKING)
    before = s.get(p.sid)
    submitted = Mock()
    writes = Mock()
    monkeypatch.setattr(s, "prompt_submitted", submitted)
    monkeypatch.setattr(p.app.state.writes, "record", writes)
    for name in ("SessionStart", "UserPromptSubmit", "PermissionRequest", "PostToolUse", "Stop", "SessionEnd"):
        p.hook(name, SIDE, tool_name="Bash", last_assistant_message="private")
    p.hook("Stop", SIDE, path=False)
    p.hook("Stop", None)
    p.hook("Stop", THREAD, transcript_path=str(p.path(SIDE)))
    p.capture(screens.CODEX_COMMAND)
    live = s.live_of(p.sid)
    assert live.screen.text == screens.CODEX_COMMAND
    assert not submitted.called and not writes.called
    after = s.get(p.sid)
    assert before.state == after.state == "busy" and before.updated_at == after.updated_at
    assert after.last_message == "previous" and not after.pending
    assert live.transcript == live.hook_transcript == str(p.path(THREAD))
    assert s.record(p.sid).agent_id == THREAD
    p.hook("Stop", path=False, last_assistant_message="main")
    p.hook("UserPromptSubmit", SIDE)
    p.capture(screens.CODEX_WORKING)
    assert s.get(p.sid).state == "idle" and s.get(p.sid).last_message == "main"
    p.hook("UserPromptSubmit")
    submitted.assert_called_once_with(p.sid, None)


def test_guard_restored_only_in_same_launch(pane: Pane, make_app: Callable[..., FastAPI]) -> None:
    p = pane
    p.hook("SessionStart", SIDE)
    p.hook("PermissionRequest", tool_name="Bash")
    p.start(make_app)
    p.capture(screens.CODEX_COMMAND)
    s = p.sessions
    assert "Terminal" in s.get(p.sid).pending.note
    approvals = p.app.state.approvals
    for strict in (False, True):
        with pytest.raises(Conflict, match="Terminal"):
            approvals.approve(p.sid, None, strict)
    with pytest.raises(Conflict, match="Terminal"):
        approvals.deny(p.sid)
    assert not p.pane.sent
    record = s.record(p.sid)
    s.interrupt(record)
    s.launch(s.runtime_of(record), record.cwd, [], None, True, again=record)
    p.hook("Stop", SIDE, status=401)
    assert not s.live_of(p.sid).multiple_threads


def test_new_and_resume_isolate_previous_events(pane: Pane) -> None:
    p = pane
    p.hook("SessionStart")
    p.hook("Stop", last_assistant_message="old")
    p.hook("SessionStart", OTHER)
    p.hook("UserPromptSubmit", OTHER)
    p.hook("Stop", THREAD, last_assistant_message="late")
    p.hook("SessionEnd", THREAD)
    p.hook("Stop", SIDE, last_assistant_message="side")
    (p.fds / "3").symlink_to(p.path(THREAD))
    p.path(THREAD).touch()
    p.capture(screens.CODEX_IDLE)
    s = p.sessions
    assert s.record(p.sid).agent_id == OTHER
    assert s.get(p.sid).state == "busy" and s.get(p.sid).last_message is None
    p.hook("SessionStart", source="resume")
    p.hook("Stop", OTHER)
    p.capture(screens.CODEX_IDLE)
    assert s.record(p.sid).agent_id == THREAD


@pytest.mark.parametrize(
    "relation", [{"attached_thread": True}, {"attached_to_thread_id": THREAD}, {"thread_source": "tui_side_chat"}]
)
def test_pre_upgrade_binding(pane: Pane, make_app: Callable[..., FastAPI], relation: dict[str, object]) -> None:
    p = pane
    p.file(SIDE, forked_from_id=THREAD, **relation)
    p.hook("Stop", last_assistant_message="wrong")
    record = p.sessions.record(p.sid)
    record.agent_id = SIDE
    p.sessions.repo.upsert(record)
    live = p.sessions.live_of(p.sid)
    live.hook.launch = None
    p.sessions.repo.save_hook_state(p.sid, live.hook.dump(), None)
    with closing(sqlite3.connect(p.home / "state_5.sqlite")) as db:
        db.execute("CREATE TABLE threads(id TEXT, rollout_path TEXT)")
        db.execute("INSERT INTO threads VALUES (?,?)", (SIDE, str(p.path(SIDE))))
        db.commit()
    (p.fds / "3").symlink_to(p.path(SIDE))
    p.start(make_app)
    p.capture(screens.CODEX_COMMAND)
    assert p.sessions.live_of(p.sid).multiple_threads
    assert not p.sessions.get(p.sid).last_message and not p.sessions.transcript_of(p.sid)
    assert p.sessions.record(p.sid).agent_id is None
    p.start(make_app)
    assert p.sessions.live_of(p.sid).multiple_threads
    (p.fds / "4").symlink_to(p.path(THREAD))
    p.capture(screens.CODEX_IDLE)
    assert p.sessions.record(p.sid).agent_id == THREAD
    assert p.sessions.transcript_of(p.sid) == str(p.path(THREAD))


def test_missing_or_partial_identity_is_not_main(pane: Pane) -> None:
    p = pane
    p.hook("UserPromptSubmit", path=False)
    p.hook("UserPromptSubmit", None)
    p.hook("UserPromptSubmit", OTHER, transcript_path=str(p.path(THREAD)))
    p.path(THREAD).write_text(rec("session_meta", id=THREAD).strip())
    p.hook("UserPromptSubmit")
    assert p.sessions.live_of(p.sid).hook is None


def test_no_retry_or_screen_confirmation_in_a_shared_pane(pane: Pane) -> None:
    p = pane
    p.hook("UserPromptSubmit")
    checks = p.app.state.terminal.submits
    checks.verdicts = lambda: True
    record = p.sessions.record(p.sid)
    checks.clock = lambda: 0
    mark = checks.mark()
    checks.expect(p.sid, record.pane, p.sessions.runtime_of(record), "hello", 0, [])
    checks.pressed(p.sid)
    p.hook("UserPromptSubmit", SIDE)
    checks.clock = lambda: 100
    checks.check()
    assert checks.outcome(p.sid, mark, 0) is None and not p.pane.sent


@pytest.mark.parametrize("attached", [False, True])
def test_restart_while_previous_rollout_stays_open(
    pane: Pane, make_app: Callable[..., FastAPI], attached: bool
) -> None:
    p = pane
    p.hook("SessionStart")
    p.capture(screens.CODEX_IDLE)
    p.hook("SessionStart", OTHER)
    p.hook("UserPromptSubmit", OTHER)
    if attached:
        p.hook("SessionStart", SIDE)
    p.capture(screens.CODEX_WORKING)
    previous = p.sessions.get(p.sid)
    (p.fds / "3").symlink_to(p.path(THREAD))
    p.path(THREAD).touch()
    p.path(OTHER).unlink()  # neither the path nor an index available after restart
    p.start(make_app)
    p.capture(screens.CODEX_WORKING)
    live = p.sessions.live_of(p.sid)
    assert live.main_thread == p.sessions.record(p.sid).agent_id == OTHER
    assert live.transcript is None and live.multiple_threads is attached
    current = p.sessions.get(p.sid)
    assert current.state == previous.state == "busy"
    assert current.updated_at == previous.updated_at and current.last_message == previous.last_message
    p.file(OTHER)
    (p.fds / "3").unlink()
    (p.fds / "4").symlink_to(p.path(OTHER))
    p.capture(screens.CODEX_WORKING)
    assert live.transcript == str(p.path(OTHER))


def test_fork_ignores_source_rollout_and_late_start_even_after_restart(
    pane: Pane, make_app: Callable[..., FastAPI]
) -> None:
    p = pane
    record = p.sessions.record(p.sid)
    record.fork_of, record.fork_source_id = "original", THREAD
    p.sessions.repo.upsert(record)
    (p.fds / "3").symlink_to(p.path(THREAD))
    p.hook("SessionStart", THREAD)
    p.capture(screens.CODEX_IDLE)
    assert p.sessions.transcript_of(p.sid) is None
    assert p.sessions.record(p.sid).agent_id is None
    (p.fds / "4").symlink_to(p.path(OTHER))
    p.hook("SessionStart", OTHER)
    p.capture(screens.CODEX_IDLE)
    p.start(make_app)
    p.file(THREAD)  # another turn there, now the newer file
    p.hook("SessionStart", THREAD)
    p.capture(screens.CODEX_IDLE)
    assert p.sessions.record(p.sid).agent_id == OTHER
    assert p.sessions.transcript_of(p.sid) == str(p.path(OTHER))
    assert THREAD not in p.sessions.repo.agent_ids_of(p.sid)
    said = p.app.state.directory.conversation(p.sid, 0, 50)
    assert [item.text for item in said.items] == [OTHER]
