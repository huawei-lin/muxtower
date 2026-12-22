"""An adopted pane may name a home muxtower has no reader for: ordinary input still works there."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.agents.codex.processes import CodexProcesses
from muxtower.approval.auto import AutoApprover
from muxtower.errors import Conflict
from muxtower.sessions.models import UpdateSession
from tests import screens
from tests.fakes import FakePane, FakeTmux
from tests.test_codex import rec
from tests.test_pane_threads import SIDE


class Adopted:
    def __init__(self, make_app: Callable[..., FastAPI], tmux: FakeTmux, root: Path, home: str) -> None:
        self.root, self.proc = root, root / "proc"
        (self.proc / "123" / "fd").mkdir(parents=True, exist_ok=True)
        (self.proc / "123" / "environ").write_bytes(b"TERM=xterm\0CODEX_HOME=" + home.encode() + b"\0")
        self.pane: FakePane = tmux.add_pane("default", "work", "codex")
        self.pane.info = replace(self.pane.info, pid=123)
        self.pane.screen = screens.CODEX_COMMAND
        self.start(make_app)
        (record,) = self.app.state.sessions.repo.list()
        self.sid = record.id

    def start(self, make_app: Callable[..., FastAPI]) -> None:
        self.app = make_app()
        self.app.state.monitor.processes = CodexProcesses(self.root, self.proc, binary="codex")
        self.app.state.sessions.account_readers.proc = self.proc
        self.app.state.monitor.tick()


@pytest.fixture(params=["absolute", "relative"])
def adopted(
    request: pytest.FixtureRequest,
    make_app: Callable[..., FastAPI],
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Adopted:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    home = str(tmp_path / "elsewhere") if request.param == "absolute" else "elsewhere"
    return Adopted(make_app, tmux, tmp_path, home)


@pytest.mark.parametrize("answer", ["approve", "deny", "auto"])
async def test_unconfigured_home_allows_ordinary_answers(adopted: Adopted, answer: str) -> None:
    a = adopted
    approvals = a.app.state.approvals
    if answer == "approve":
        approvals.approve(a.sid, None)
    elif answer == "deny":
        approvals.deny(a.sid)
    else:
        a.app.state.sessions.update(a.sid, UpdateSession(auto_approve=True))
        await AutoApprover(approvals, a.app.state.mcp.session_tools.audit)._try(a.sid)
    assert a.pane.sent


def test_unconfigured_home_retries_enter_and_settles(adopted: Adopted) -> None:
    a = adopted
    s = a.app.state.sessions
    checks = a.app.state.terminal.submits
    record = s.record(a.sid)
    checks.clock = lambda: 0
    checks.expect(a.sid, record.pane, s.runtime_of(record), "hello", 0, [])
    checks.pressed(a.sid)
    a.pane.screen = "› hello\n\n  ? for shortcuts\n"
    for now in (10, 20, 30):
        checks.clock = lambda now=now: now
        checks.check()
    assert ("key", "Enter") in a.pane.sent
    assert checks.unsent(a.sid)  # told "typed but not sent", not left pending forever


def test_unconfigured_home_keeps_saved_guard_for_its_pane(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    side = tmp_path / "sessions" / f"rollout-example-{SIDE}.jsonl"
    side.parent.mkdir()
    side.write_text(rec("session_meta", id=SIDE, attached_thread=True))
    fd = tmp_path / "proc" / "123" / "fd" / "3"
    fd.parent.mkdir(parents=True)
    fd.symlink_to(side)
    a = Adopted(make_app, tmux, tmp_path, str(tmp_path))  # the default home: read, and a side chat seen
    assert a.app.state.sessions.live_of(a.sid).multiple_threads
    fd.unlink()
    (tmp_path / "proc" / "123" / "environ").write_bytes(b"CODEX_HOME=" + str(tmp_path / "elsewhere").encode() + b"\0")
    a.start(make_app)  # the same pane process, now naming a home no reader covers
    for act in (lambda: a.app.state.approvals.approve(a.sid, None), lambda: a.app.state.approvals.deny(a.sid)):
        with pytest.raises(Conflict, match="Terminal"):
            act()
    assert not a.pane.sent


def test_guarded_retry_settles_unproved_instead_of_waiting(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    side = tmp_path / "sessions" / f"rollout-example-{SIDE}.jsonl"
    side.parent.mkdir()
    side.write_text(rec("session_meta", id=SIDE, attached_thread=True))
    fd = tmp_path / "proc" / "123" / "fd" / "3"
    fd.parent.mkdir(parents=True)
    fd.symlink_to(side)
    a = Adopted(make_app, tmux, tmp_path, str(tmp_path))
    fd.unlink()
    a.pane.info = replace(a.pane.info, pid=0)  # unreadable: the saved guard stays
    a.start(make_app)
    s = a.app.state.sessions
    checks = a.app.state.terminal.submits
    record = s.record(a.sid)
    checks.clock = lambda: 0
    checks.expect(a.sid, record.pane, s.runtime_of(record), "hello", 0, [])
    checks.pressed(a.sid)
    typed = checks._typed[a.sid]
    a.pane.screen = "› hello\n\n  ? for shortcuts\n"
    for now in (10, 20):
        checks.clock = lambda now=now: now
        checks.check()
    assert not a.pane.sent and not checks.unsent(a.sid)
    assert typed.told.is_set() and typed.went is None
