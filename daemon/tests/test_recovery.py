"""Sessions a restart interrupted: told apart from those that ended (never dropped when that is not sure),
kept with what starts them again, and started again, under their own id, only as the owner says."""

import dataclasses
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.config import RecoverySettings
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.interrupted import gone, launch_options
from muxtower.sessions.live import HookState
from muxtower.sessions.models import CreateSession
from muxtower.sessions.ports import SessionRecord, SessionSource
from muxtower.terminal.ports import PaneRef
from tests.fakes import FakeTmux, mcp_config

pytestmark = pytest.mark.usefixtures("signed_in")  # the concierge on its automatic runtime: one signed in

SOCKET = "muxtower"
AGENT = "4f1c2e8a-1b2c-4d3e-8f90-123456789abc"


def test_its_options_are_kept_and_never_its_prompt() -> None:
    runtimes = load_runtimes(None)
    claude, codex = runtimes["claude-code"].config, runtimes["codex"].config
    args = ["--model", "opus", "--permission-mode", "plan", "--verbose", "Fix the build", "--resume", "old"]
    assert launch_options(args, claude) == ["--model", "opus", "--permission-mode", "plan", "--verbose"]
    assert launch_options(["--resume=old", "--add-dir", "/srv/x", "hi"], claude) == ["--add-dir", "/srv/x"]
    assert launch_options(["-c", "model=o3", "resume", "abc", "go on"], codex) == ["-c", "model=o3"]


def _record(server: str | None) -> SessionRecord:
    return SessionRecord(
        id="s1", name="w", runtime="claude-code", cwd="/srv", source=SessionSource.LAUNCHED,
        pane=PaneRef(SOCKET, "%1"), tmux_session="mxt-s1", hook_token_hash=None, auto_approve=False,
        created_at=__import__("datetime").datetime.now(), server_id=server,
    )  # fmt: skip


def test_gone_is_ended_only_when_its_own_server_is_known_to_have_closed_it() -> None:
    assert gone(_record("1:10"), "1:10", None) == "ended"  # the same server runs on: its pane closed
    assert gone(_record("1:10"), "2:20", None) == "interrupted"  # another server: a restart
    assert gone(_record("1:10"), None, None) == "interrupted"  # none, and never seen this run: a restart
    assert gone(_record("1:10"), None, "1:10") == "ended"  # seen this run: its last pane took it along
    assert gone(_record("1:10"), None, "3:30") == "interrupted"
    assert gone(_record(None), "1:10", "1:10") == "interrupted"  # where it ran is not known: kept


def _start(app: FastAPI, tmux: FakeTmux, tmp_path: Path, name: str, *args: str) -> tuple[str, str]:
    made = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name=name, args=list(args)))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == made.tmux_session)
    return made.id, pane.info.pane_id


def _restart(tmux: FakeTmux) -> None:
    """The machine restarts: every pane is gone, and the next tmux server is another one."""
    tmux.panes.clear()
    tmux.servers[SOCKET] = None


def test_a_restart_keeps_sessions_and_a_closed_pane_drops_its_own(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    monitor, repo = app.state.monitor, app.state.sessions.repo
    kept, _ = _start(app, tmux, tmp_path, "worker", "--model", "opus", "Fix the build")
    closed, closed_pane = _start(app, tmux, tmp_path, "scratch")
    monitor.tick()
    del tmux.panes[(SOCKET, closed_pane)]  # /exit: the same server runs on
    monitor.tick()
    assert repo.get(closed) is None and repo.get(kept).interrupted_at is None

    fresh = make_app()  # the daemon restarts too, with the machine
    _restart(tmux)
    fresh.state.monitor.tick()
    record = fresh.state.sessions.repo.get(kept)
    assert record.interrupted_at is not None and record.launch_args == ["--model", "opus"]
    listed = {s.id: s for s in fresh.state.directory.list()}
    assert listed[kept].interrupted_at and not listed[kept].capabilities.screen

    # A new server: a pane of the same id is not the interrupted session's, and is adopted as its own.
    tmux.servers[SOCKET] = "9:99"
    tmux.add_pane(SOCKET, "elsewhere", "claude")
    fresh.state.monitor.tick()
    assert fresh.state.sessions.repo.get(kept).interrupted_at is not None
    assert any(r.source == SessionSource.ADOPTED for r in fresh.state.sessions.repo.list())


def test_another_server_on_the_socket_means_a_restart(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    session_id, pane_id = _start(app, tmux, tmp_path, "worker")
    app.state.monitor.tick()
    again = make_app()
    del tmux.panes[(SOCKET, pane_id)]
    tmux.servers[SOCKET] = "7:77"  # tmux restarted (a new server), the daemon with it
    again.state.monitor.tick()
    assert again.state.sessions.repo.get(session_id).interrupted_at is not None


def test_started_again_under_its_own_id_resuming_its_conversation(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    session_id, pane_id = _start(app, tmux, tmp_path, "worker", "--model", "opus", "Fix the build")
    sessions = app.state.sessions
    sessions.know_agent(sessions.repo.get(session_id), f"/home/dev/.claude/projects/x/{AGENT}.jsonl")
    app.state.teams.set_role(session_id, "worker", None)
    app.state.directory.pin(session_id, True)
    sessions.live_of(session_id).hook = HookState(AgentState.BUSY, at=time.monotonic())
    sessions.repo.save_hook_state(session_id, sessions.live_of(session_id).hook.dump())
    fresh = make_app()
    _restart(tmux)
    fresh.state.monitor.tick()
    client = TestClient(fresh)
    _, token = fresh.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {token}"}

    asked = client.get("/v1/recovery", headers=auth).json()
    assert asked["mode"] == "ask" and [s["id"] for s in asked["sessions"]] == [session_id]
    (started,) = client.post("/v1/recovery", json={"session_ids": [session_id]}, headers=auth).json()
    assert started["id"] == session_id and started["interrupted_at"] is None
    pane = next(p for p in tmux.panes.values() if p.info.session_name == started["tmux_session"])
    assert pane.argv[pane.argv.index("--model") + 1] == "opus" and "Fix the build" not in pane.argv
    assert pane.argv[-2:] == ["--resume", AGENT]
    assert pane.sent == []  # nothing sent: it does not carry on by itself
    listed = next(s for s in client.get("/v1/sessions", headers=auth).json() if s["id"] == session_id)
    assert (listed["name"], listed["team_role"], listed["pinned"]) == ("worker", "worker", True)  # its own still
    assert listed["state"] != "busy"  # what it was doing before is no more
    assert client.post("/v1/recovery", json={"session_ids": [session_id]}, headers=auth).json() == []  # once


def test_the_owner_may_let_one_go(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> None:
    app = make_app()
    keep, _ = _start(app, tmux, tmp_path, "keep")
    drop, _ = _start(app, tmux, tmp_path, "drop")
    fresh = make_app()
    _restart(tmux)
    fresh.state.monitor.tick()
    client = TestClient(fresh)
    _, token = fresh.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {token}"}
    assert client.post("/v1/recovery", json={"session_ids": [keep]}, headers=auth).status_code == 200
    assert fresh.state.sessions.repo.get(drop).interrupted_at is not None  # unticked: still waiting
    assert client.delete(f"/v1/sessions/{drop}", headers=auth).status_code == 204
    assert fresh.state.sessions.repo.get(drop) is None


def test_the_mode_says_ask_start_again_or_let_go(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    for mode, expect in (("ask", "interrupted"), ("auto", "running"), ("off", "gone")):
        tmux.panes.clear()
        tmux.servers.clear()
        app = make_app(**{"state_dir": tmp_path / mode})
        session_id, _ = _start(app, tmux, tmp_path, mode)
        fresh = make_app(**{"state_dir": tmp_path / mode})
        _restart(tmux)
        fresh.state.monitor.tick()
        fresh.state.recovery.settings = RecoverySettings(mode=mode)  # type: ignore[arg-type]
        asked = fresh.state.recovery.check()
        record = fresh.state.sessions.repo.get(session_id)
        found = "gone" if record is None else "interrupted" if record.interrupted_at else "running"
        assert (found, asked) == (expect, 1 if mode == "ask" else 0)
        assert fresh.state.recovery.check() == 0  # told once


def test_an_adopted_session_is_kept_only_when_its_conversation_can_be_resumed(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    known = tmux.add_pane("default", "known", "claude")
    tmux.add_pane("default", "unknown", "claude")
    app.state.monitor.tick()
    adopted = {r.tmux_session: r for r in app.state.sessions.repo.list() if r.source == SessionSource.ADOPTED}
    app.state.sessions.know_agent(adopted["known"], f"/x/{AGENT}.jsonl")
    del known
    fresh = make_app()
    tmux.panes.clear()
    tmux.servers["default"] = None
    fresh.state.monitor.tick()
    left = {r.tmux_session: r for r in fresh.state.sessions.repo.list()}
    assert left["known"].interrupted_at is not None and "unknown" not in left


def test_a_terminal_picks_all_some_or_none() -> None:
    from muxtower.cli.recover import _pick

    listed = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    assert _pick(listed, "a") == listed and _pick(listed, "") == []
    assert _pick(listed, "1 3") == [{"id": "a"}, {"id": "c"}]
    assert _pick(listed, "n") == []
    assert _pick(listed, "4") is None and _pick(listed, "1 x") is None


def test_the_concierge_waits_to_be_resumed_rather_than_starting_anew(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    on = {"concierge.enabled": True, "concierge.cwd": tmp_path / "home"}
    app = make_app(**on)
    concierge = app.state.concierge
    concierge.ensure()
    first = concierge.session_id
    fresh = make_app(**on)
    _restart(tmux)
    fresh.state.monitor.tick()
    assert fresh.state.concierge.ensure() is False  # interrupted: waits for the owner, no second one
    assert fresh.state.concierge.session_id == first and tmux.panes == {}
    (again,) = fresh.state.recovery.recover([first])
    assert again.id == first
    pane = next(iter(tmux.panes.values()))
    assert mcp_config(pane.argv).exists() and "--model=sonnet" in pane.argv  # its own MCP and model, as started
    assert fresh.state.directory.get(first).role == "concierge"
    fresh.state.sessions.forget(first)  # had the owner let it go instead: a new one starts
    assert fresh.state.concierge.ensure() is True and fresh.state.concierge.session_id != first


def test_a_recovery_whose_agent_exits_at_once_waits_again_and_is_not_retried_by_itself(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    session_id, _ = _start(app, tmux, tmp_path, "worker")
    sessions = app.state.sessions
    sessions.know_agent(sessions.repo.get(session_id), f"/home/dev/.claude/projects/x/{AGENT}.jsonl")
    fresh = make_app()
    _restart(tmux)
    fresh.state.monitor.tick()
    tmux.servers[SOCKET] = "5:55"
    recovery = fresh.state.sessions.ended_early.__self__
    recovery.settings.mode = "auto"
    (started,) = recovery.recover([session_id])
    fresh.state.monitor.tick()  # its server learnt
    pane = next(p for p in tmux.panes.values() if p.info.session_name == started.tmux_session)
    del tmux.panes[(SOCKET, pane.info.pane_id)]  # `--resume` on a conversation it no longer has: exit 1
    fresh.state.monitor.tick()
    record = fresh.state.sessions.repo.get(session_id)
    assert record is not None and record.interrupted_at is not None  # waits again, with what starts it
    panes = len(tmux.panes)
    recovery.check()
    fresh.state.monitor.tick()
    assert len(tmux.panes) == panes  # auto does not start it again by itself, over and over


def test_a_recovery_archived_soon_after_is_not_interrupted_again(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    session_id, _ = _start(app, tmux, tmp_path, "worker")
    sessions = app.state.sessions
    sessions.know_agent(sessions.repo.get(session_id), f"/home/dev/.claude/projects/x/{AGENT}.jsonl")
    fresh = make_app()
    _restart(tmux)
    fresh.state.monitor.tick()
    tmux.servers[SOCKET] = "5:55"
    recovery = fresh.state.sessions.ended_early.__self__
    recovery.recover([session_id])
    seen = fresh.state.sessions.repo.get(session_id)  # an older look
    fresh.state.archiver.archive(session_id)
    assert recovery.ended_early(seen) is False
    assert fresh.state.sessions.repo.get(session_id) is None  # no interrupted record beside its archive
    assert fresh.state.archiver.archive_store.record(session_id) is not None


def test_a_failed_recovery_archived_between_the_look_and_the_interrupt_is_not_left_live(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    """The archive lands after ended_early looked (archived: no) but before it interrupts: the archive wins."""
    app = make_app()
    session_id, _ = _start(app, tmux, tmp_path, "worker")
    sessions = app.state.sessions
    sessions.know_agent(sessions.repo.get(session_id), f"/home/dev/.claude/projects/x/{AGENT}.jsonl")
    fresh = make_app()
    _restart(tmux)
    fresh.state.monitor.tick()
    tmux.servers[SOCKET] = "5:55"
    recovery = fresh.state.sessions.ended_early.__self__
    recovery.recover([session_id])
    seen = fresh.state.sessions.repo.get(session_id)
    interrupt = fresh.state.sessions.interrupt

    def archived_first(record: SessionRecord) -> None:
        fresh.state.archiver.archive(session_id)  # the owner archives it right then
        interrupt(record)

    fresh.state.sessions.interrupt = archived_first
    assert recovery.ended_early(seen) is True
    assert fresh.state.sessions.repo.get(session_id) is None  # no interrupted record beside its archive
    assert fresh.state.archiver.archive_store.record(session_id) is not None


def test_an_interrupted_helper_id_resumes_the_parent(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    from muxtower.agents.codex.processes import CodexProcesses
    from muxtower.agents.processes import AgentProcesses
    from tests.test_codex import THREAD, rec

    day = tmp_path / "sessions"
    day.mkdir(exist_ok=True)
    (day / f"rollout-example-{THREAD}.jsonl").write_text(rec("session_meta", id=THREAD))
    (day / f"rollout-example-{AGENT}.jsonl").write_text(
        rec("session_meta", parent_thread_id=THREAD, source={"subagent": {"other": "guardian"}})
    )
    sessions = app.state.sessions
    made = sessions.create(CreateSession(runtime="codex", cwd=str(tmp_path)))
    record = sessions.repo.get(made.id)
    record.agent_id = AGENT
    sessions.repo.upsert(record)
    _restart(tmux)
    app.state.monitor.tick()
    recovery = app.state.recovery
    recovery.resumability.processes = AgentProcesses([CodexProcesses(tmp_path, binary="codex")])
    recovery.recover([made.id])
    pane = next(iter(tmux.panes.values()))
    assert THREAD in pane.argv and AGENT not in pane.argv


def test_live_pane_replaces_an_old_helper_hook_and_id(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    from tests.test_codex import THREAD, rec
    from tests.test_linking import FakeProcesses

    parent = tmp_path / f"rollout-main-{THREAD}.jsonl"
    parent.write_text(rec("session_meta", id=THREAD))
    child = tmp_path / f"rollout-child-{AGENT}.jsonl"
    child.write_text(rec("session_meta", source={"subagent": "review"}, parent_thread_id=THREAD))
    sessions = app.state.sessions
    made = sessions.create(CreateSession(runtime="codex", cwd=str(tmp_path)))
    record = sessions.repo.get(made.id)
    record.agent_id = AGENT
    sessions.repo.upsert(record)
    live = sessions.live_of(made.id)
    live.hook_transcript = live.transcript = str(child)
    pane = next(iter(tmux.panes.values()))
    pane.info = dataclasses.replace(pane.info, pid=4242)
    app.state.monitor.processes = FakeProcesses({}, {pane.info.pid: str(parent)})
    app.state.monitor.tick()
    assert live.hook_transcript is None and live.transcript == str(parent)
    assert sessions.repo.get(made.id).agent_id == THREAD


@pytest.mark.parametrize("runtime", ["claude-code", "codex", "antigravity"])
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


_IDLE_PROMPTS = {
    "claude-code": "────────────\n❯ \n────────────\n",
    "codex": "› \n",
    "antigravity": "────────────\n> \n────────────\n? for shortcuts\n",
}

_TRUST_PROMPTS = {
    "claude-code": "Do you trust this folder?\nEnter to confirm",
    "codex": "Do you trust the contents of this directory?\n› 1. Yes",
    "antigravity": "Do you trust the contents of this project?\n> 1. Yes",
}


@pytest.mark.parametrize("runtime", ["claude-code", "codex", "antigravity"])
def test_recovery_preserves_timeline_order_and_recovers_busy_and_recent_first(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, runtime: str
) -> None:
    from datetime import UTC, datetime, timedelta

    from muxtower.hooks.events import HookEvent

    app = make_app()
    sessions = app.state.sessions
    now = datetime.now(UTC)
    old_t = now - timedelta(days=2)
    busy_t = now - timedelta(minutes=30)
    recent_t = now - timedelta(minutes=5)

    old_s = sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path), name="old-idle"))
    busy_s = sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path), name="busy-work"))
    recent_s = sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path), name="recent-idle"))

    # Give each an agent id and distinct historical created_at / last_active_at timestamps.
    for sid, at, busy in ((old_s.id, old_t, False), (busy_s.id, busy_t, True), (recent_s.id, recent_t, False)):
        rec = sessions.repo.get(sid)
        assert rec is not None
        rec.agent_id = AGENT
        rec.last_active_at = at
        sessions.repo.upsert(rec)
        with sessions.repo.db.connect() as conn:  # type: ignore[attr-defined]
            conn.execute("UPDATE sessions SET created_at = ? WHERE id = ?", (at.isoformat(), sid))
        hook = HookState(AgentState.BUSY if busy else AgentState.IDLE, at=time.monotonic() - (now - at).total_seconds())
        sessions.repo.save_hook_state(sid, hook.dump())

    # Reboot: panes vanish and a fresh daemon starts.
    fresh = make_app()
    _restart(tmux)
    fresh.state.monitor.tick()

    # Even while interrupted, timeline timestamps stay at each session's real last_active_at.
    interrupted = {s.id: s for s in fresh.state.recovery.interrupted()}
    assert abs((interrupted[old_s.id].updated_at - old_t).total_seconds()) < 2
    assert abs((interrupted[busy_s.id].updated_at - busy_t).total_seconds()) < 2
    assert abs((interrupted[recent_s.id].updated_at - recent_t).total_seconds()) < 2

    # Auto-recovery recovers busy sessions first, then most recently active first (not hex ID order).
    launched: list[str] = []
    orig_recover = fresh.state.recovery._recover

    def record_order(session_id: str, *, auto_continue: bool = False):  # type: ignore[no-untyped-def]
        launched.append(session_id)
        return orig_recover(session_id, auto_continue=auto_continue)

    fresh.state.recovery._recover = record_order  # type: ignore[method-assign]
    fresh.state.recovery.settings = RecoverySettings(mode="auto")
    assert fresh.state.recovery.check() == 0
    assert launched == [busy_s.id, recent_s.id, old_s.id]

    # Simulate fresh tmux pane activity (including idle TUI redraws) and passive SessionStart hooks on idle panes.
    for sid in (old_s.id, recent_s.id):
        rec = fresh.state.sessions.repo.get(sid)
        assert rec is not None
        pane = tmux.panes[(SOCKET, rec.pane.pane_id)]
        pane.screen = _IDLE_PROMPTS[runtime]
        pane.info = dataclasses.replace(pane.info, activity=int(time.time()) + 5)
    fresh.state.monitor.tick()

    # Passive SessionStart hook on resumed idle session must not overwrite updated_at.
    old_rec = fresh.state.sessions.repo.get(old_s.id)
    assert old_rec is not None
    fresh.state.sessions.holds_token = lambda _sid, _tok: True  # type: ignore[method-assign]
    fresh.state.sessions.apply_hook(old_s.id, "tok", HookEvent(hook_event_name="SessionStart", source="resume"))
    fresh.state.monitor.tick()

    by_id = {s.id: s for s in fresh.state.sessions.list()}
    assert abs((by_id[old_s.id].updated_at - old_t).total_seconds()) < 2
    assert abs((by_id[recent_s.id].updated_at - recent_t).total_seconds()) < 2
    assert by_id[recent_s.id].updated_at > by_id[old_s.id].updated_at

    # A subsequent normal daemon restart (with live panes still ticking activity) still preserves timeline order.
    restarted = make_app()
    restarted.state.monitor.tick()
    after_restart = {s.id: s for s in restarted.state.sessions.list()}
    assert abs((after_restart[old_s.id].updated_at - old_t).total_seconds()) < 2
    assert abs((after_restart[recent_s.id].updated_at - recent_t).total_seconds()) < 2


@pytest.mark.parametrize("runtime", ["claude-code", "codex", "antigravity"])
def test_auto_recovery_continues_interrupted_busy_sessions_once_prompt_is_ready(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, runtime: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from muxtower.recovery.service import AUTO_CONTINUE_PROMPT

    monkeypatch.setattr("muxtower.terminal.service.time.sleep", lambda _s: None)
    app = make_app()
    sessions = app.state.sessions
    busy_s = sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path), name="busy"))
    idle_s = sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path), name="idle"))

    for sid, state in ((busy_s.id, AgentState.BUSY), (idle_s.id, AgentState.IDLE)):
        rec = sessions.repo.get(sid)
        assert rec is not None
        rec.agent_id = AGENT
        sessions.repo.upsert(rec)
        sessions.repo.save_hook_state(sid, HookState(state, at=time.monotonic()).dump())

    fresh = make_app()
    _restart(tmux)
    fresh.state.monitor.tick()
    fresh.state.recovery.settings = RecoverySettings(mode="auto")
    assert fresh.state.recovery.check() == 0

    busy_rec = fresh.state.sessions.repo.get(busy_s.id)
    idle_rec = fresh.state.sessions.repo.get(idle_s.id)
    assert busy_rec is not None and idle_rec is not None
    assert busy_rec.interrupted_busy is True and idle_rec.interrupted_busy is False

    busy_pane = tmux.panes[(SOCKET, busy_rec.pane.pane_id)]
    idle_pane = tmux.panes[(SOCKET, idle_rec.pane.pane_id)]

    def set_screen(pane, text: str) -> None:  # type: ignore[no-untyped-def]
        pane.screen = text
        pane.info = dataclasses.replace(pane.info, activity=int(time.time()) + 5)

    # While booting (empty screen) or blocked on a trust dialog, nothing is sent yet.
    set_screen(busy_pane, "")
    set_screen(idle_pane, _IDLE_PROMPTS[runtime])
    fresh.state.monitor.tick()
    assert busy_pane.sent == [] and idle_pane.sent == []

    set_screen(busy_pane, _TRUST_PROMPTS[runtime])
    fresh.state.monitor.tick()
    assert busy_pane.sent == []

    # Once the prompt box is drawn and the session is idle, the continuation prompt is sent exactly once.
    set_screen(busy_pane, _IDLE_PROMPTS[runtime])
    fresh.state.monitor.tick()
    assert busy_pane.sent == [("text", AUTO_CONTINUE_PROMPT), ("key", "Enter")]
    assert idle_pane.sent == []
    assert fresh.state.sessions.repo.get(busy_s.id).interrupted_busy is False  # type: ignore[union-attr]

    # Subsequent ticks never re-send it.
    set_screen(busy_pane, _IDLE_PROMPTS[runtime])
    fresh.state.monitor.tick()
    assert busy_pane.sent == [("text", AUTO_CONTINUE_PROMPT), ("key", "Enter")]


def test_auto_continue_guards_stale_hook_manual_recover_owner_input_and_double_reboot(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from muxtower.recovery.service import AUTO_CONTINUE_PROMPT
    from muxtower.terminal.models import SendInput

    monkeypatch.setattr("muxtower.terminal.service.time.sleep", lambda _s: None)

    # 1. A cancelled/stale busy hook clears its persisted hook_state and does not auto-continue after reboot.
    app = make_app(state_dir=tmp_path / "stale")
    stale_s = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="stale"))
    rec = app.state.sessions.repo.get(stale_s.id)
    assert rec is not None
    rec.agent_id = AGENT
    app.state.sessions.repo.upsert(rec)
    live = app.state.sessions.live_of(stale_s.id)
    live.hook = HookState(AgentState.BUSY, at=time.monotonic() - 120)
    app.state.sessions.repo.save_hook_state(stale_s.id, live.hook.dump())
    pane = tmux.panes[(SOCKET, rec.pane.pane_id)]
    pane.screen = _IDLE_PROMPTS["claude-code"]
    app.state.monitor.tick()  # first sight learns screen.since = now
    assert live.screen is not None
    live.screen.since -= 120
    app.state.monitor._captured.clear()
    app.state.monitor.tick()  # transitions to STALE_HOOK and clears persisted hook_state
    assert app.state.sessions.repo.load_hook_state(stale_s.id) is None

    fresh = make_app(state_dir=tmp_path / "stale")
    _restart(tmux)
    fresh.state.monitor.tick()
    fresh.state.recovery.settings = RecoverySettings(mode="auto")
    fresh.state.recovery.check()
    stale_pane = tmux.panes[(SOCKET, fresh.state.sessions.repo.get(stale_s.id).pane.pane_id)]  # type: ignore[union-attr]
    stale_pane.screen = _IDLE_PROMPTS["claude-code"]
    fresh.state.monitor.tick()
    assert stale_pane.sent == []

    # 2. Manual recovery in ask mode does not auto-continue.
    tmux.panes.clear()
    tmux.servers.clear()
    app2 = make_app(state_dir=tmp_path / "manual")
    man_s = app2.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="manual"))
    rec2 = app2.state.sessions.repo.get(man_s.id)
    assert rec2 is not None
    rec2.agent_id = AGENT
    app2.state.sessions.repo.upsert(rec2)
    app2.state.sessions.repo.save_hook_state(man_s.id, HookState(AgentState.BUSY, at=time.monotonic()).dump())
    fresh2 = make_app(state_dir=tmp_path / "manual")
    _restart(tmux)
    fresh2.state.monitor.tick()
    fresh2.state.recovery.recover([man_s.id])
    man_pane = tmux.panes[(SOCKET, fresh2.state.sessions.repo.get(man_s.id).pane.pane_id)]  # type: ignore[union-attr]
    man_pane.screen = _IDLE_PROMPTS["claude-code"]
    fresh2.state.monitor.tick()
    assert man_pane.sent == []

    # 3. Owner input before prompt-ready cancels auto-continue; double reboot before delivery preserves it.
    tmux.panes.clear()
    tmux.servers.clear()
    app3 = make_app(state_dir=tmp_path / "double")
    s_owner = app3.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="owner"))
    s_double = app3.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="double"))
    for sid in (s_owner.id, s_double.id):
        r = app3.state.sessions.repo.get(sid)
        assert r is not None
        r.agent_id = AGENT
        app3.state.sessions.repo.upsert(r)
        app3.state.sessions.repo.save_hook_state(sid, HookState(AgentState.BUSY, at=time.monotonic()).dump())

    boot1 = make_app(state_dir=tmp_path / "double")
    _restart(tmux)
    boot1.state.monitor.tick()
    boot1.state.recovery.settings = RecoverySettings(mode="auto")
    boot1.state.recovery.check()
    # Owner manually sends input to s_owner before auto-continue fires.
    boot1.state.terminal.send(s_owner.id, SendInput(text="manual nudge", enter=True))
    # Machine reboots a second time before s_double's prompt box ever rendered.
    boot2 = make_app(state_dir=tmp_path / "double")
    _restart(tmux)
    boot2.state.monitor.tick()
    boot2.state.recovery.settings = RecoverySettings(mode="auto")
    boot2.state.recovery.check()
    owner_pane = tmux.panes[(SOCKET, boot2.state.sessions.repo.get(s_owner.id).pane.pane_id)]  # type: ignore[union-attr]
    double_pane = tmux.panes[(SOCKET, boot2.state.sessions.repo.get(s_double.id).pane.pane_id)]  # type: ignore[union-attr]
    owner_pane.screen = _IDLE_PROMPTS["claude-code"]
    double_pane.screen = _IDLE_PROMPTS["claude-code"]
    boot2.state.monitor.tick()
    assert owner_pane.sent == []
    assert double_pane.sent == [("text", AUTO_CONTINUE_PROMPT), ("key", "Enter")]


def test_migration_065_backfills_last_active_at_from_session_marks(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    from muxtower.infra.db import Database
    from muxtower.sessions.repository import SqliteSessionRepository

    db = Database(tmp_path / "muxtower.db")
    db.migrate()
    finished = "2026-12-10T19:56:00+00:00"
    created = "2026-12-10T05:17:57+00:00"
    with db.connect() as conn:
        conn.execute("DELETE FROM schema_migrations WHERE version = '065_session_recovery_state'")
        conn.execute("ALTER TABLE sessions DROP COLUMN last_active_at")
        conn.execute("ALTER TABLE sessions DROP COLUMN interrupted_busy")
        conn.execute(
            """INSERT INTO sessions (id, name, runtime, cwd, source, socket, tmux_session, pane_id,
                                     auto_approve, created_at)
               VALUES ('s-old', 'old', 'claude-code', '/tmp', 'launched', 'muxtower', 'mxt-old', '%1', 0, ?)""",
            (created,),
        )
        conn.execute("INSERT INTO session_marks (session_id, finished_at) VALUES ('s-old', ?)", (finished,))

    db.migrate()
    rec = SqliteSessionRepository(db).get("s-old")
    assert rec is not None
    assert rec.last_active_at == datetime.fromisoformat(finished).astimezone(UTC)
    assert rec.interrupted_busy is False
