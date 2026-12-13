"""A runtime with `[stop] escalate` has what its closed pane left running sent SIGTERM, then SIGKILL, by
pid, each checked to be the same process; one without it (every runtime today) gets the hangup only."""

import dataclasses
import logging
import signal
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.runtimes.spec import StopConfig, load_runtimes
from muxtower.sessions.models import CreateSession
from muxtower.sessions.stopping import StopEscalation
from muxtower.terminal.ports import Proc
from tests.fakes import FakeTmux

PANE_PID, CHILD_PID = 4242, 4243


class FakeReaper:
    """A process table: `ignores` survives SIGTERM and goes on SIGKILL; `hangup` ends while the pane closes;
    `term` ends on SIGTERM. `reused` pids are given to another process during the grace."""

    def __init__(
        self, kinds: dict[int, str], reused: frozenset[int] = frozenset(),
        names: dict[int, tuple[str, ...]] | None = None, parents: dict[int, int] | None = None,
    ) -> None:  # fmt: skip
        self.table = {pid: (1000.0 + pid, kind) for pid, kind in kinds.items()}
        # what each runs as (by default the runtime's binary: the agent), and its parent (by default the pane)
        self.names = {pid: (names or {}).get(pid, ("claude",)) for pid in kinds}
        self.parents = {pid: (parents or {}).get(pid, 0 if pid == PANE_PID else PANE_PID) for pid in kinds}
        self.reused = reused
        self.sent: list[tuple[int, int]] = []
        self.on_signal: Callable[[], None] = lambda: None
        self.sleeps = 0

    def family(self, pid: int) -> list[Proc]:
        return [Proc(p, started, self.parents[p], self.names[p]) for p, (started, _) in self.table.items()]

    def running(self, proc: Proc) -> bool:
        return proc.pid in self.table and self.table[proc.pid][0] == proc.started

    def signal(self, pid: int, sig: int) -> None:
        self.on_signal()
        self.sent.append((pid, sig))
        kind = self.table[pid][1]
        if sig == signal.SIGKILL or kind == "term":
            del self.table[pid]

    def sleep(self, seconds: float) -> None:
        assert seconds == 2
        self.sleeps += 1
        if self.sleeps == 1:  # the grace after the hangup
            for pid, (started, kind) in list(self.table.items()):
                if kind == "hangup":
                    del self.table[pid]
                elif pid in self.reused:
                    self.table[pid] = (started + 50, kind)


def _escalating(app: FastAPI, reaper: FakeReaper, escalate: bool = True) -> None:
    runtime = app.state.sessions.runtimes["claude-code"]
    runtime.config = runtime.config.model_copy(update={"stop": StopConfig(grace_seconds=2, escalate=escalate)})
    app.state.sessions.stopping = StopEscalation(reaper, sleep=reaper.sleep, run=lambda work: work())


def _start(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> str:
    made = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="Plan the launch"))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == made.tmux_session)
    pane.info = dataclasses.replace(pane.info, pid=PANE_PID)
    return str(made.id)


def test_an_agent_that_ignores_sigterm_gets_sigkill_and_a_log_line(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = make_app()
    reaper = FakeReaper({PANE_PID: "ignores", CHILD_PID: "term"})
    _escalating(app, reaper)
    sid = _start(app, tmux, tmp_path)
    with caplog.at_level(logging.INFO, logger="muxtower.sessions"):
        app.state.sessions.terminate(sid)
    assert reaper.sent == [
        (PANE_PID, signal.SIGTERM), (CHILD_PID, signal.SIGTERM), (PANE_PID, signal.SIGKILL),
    ]  # fmt: skip
    told = [r.getMessage() for r in caplog.records if "ignored the hangup" in r.getMessage()]
    assert told == [
        f"session {sid}: claude-code pid {PANE_PID} ignored the hangup; SIGTERM, then SIGKILL",
        f"session {sid}: claude-code pid {CHILD_PID} ignored the hangup; SIGTERM",
    ]


def test_processes_that_end_on_the_hangup_are_never_signalled(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    reaper = FakeReaper({PANE_PID: "hangup", CHILD_PID: "hangup"})
    _escalating(app, reaper)
    app.state.sessions.terminate(_start(app, tmux, tmp_path))
    assert reaper.sent == [] and reaper.sleeps == 1


def test_a_pid_given_to_another_process_is_left_alone(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    reaper = FakeReaper({PANE_PID: "hangup", CHILD_PID: "ignores"}, reused=frozenset({CHILD_PID}))
    _escalating(app, reaper)
    app.state.sessions.terminate(_start(app, tmux, tmp_path))
    assert reaper.sent == []


def test_without_escalate_nothing_is_read_or_sent(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    reaper = FakeReaper({PANE_PID: "ignores"})
    reaper.family = lambda pid: pytest.fail("read with escalation off")  # type: ignore[method-assign]
    _escalating(app, reaper, escalate=False)
    app.state.sessions.terminate(_start(app, tmux, tmp_path))
    assert reaper.sent == [] and reaper.sleeps == 0


def test_the_archive_record_is_written_before_the_pane_closes_or_any_signal(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    reaper = FakeReaper({PANE_PID: "ignores"})
    _escalating(app, reaper)
    sid = _start(app, tmux, tmp_path)
    store = app.state.archiver.archive_store
    seen: list[str] = []
    real_kill = tmux.kill_session

    def kill_session(socket: str, name: str) -> None:
        seen.append("kept" if store.get(sid) else "not kept")
        real_kill(socket, name)

    tmux.kill_session = kill_session  # type: ignore[method-assign]
    reaper.on_signal = lambda: seen.append("kept" if store.get(sid) else "not kept")
    assert app.state.archiver.archive(sid)
    assert seen == ["kept", "kept", "kept"] and reaper.sent[-1] == (PANE_PID, signal.SIGKILL)


def test_a_pane_that_will_not_close_leaves_its_session_unarchived(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    sid = _start(app, tmux, tmp_path)

    def refuse(socket: str, name: str) -> None:
        raise OSError("tmux did not answer")

    tmux.kill_session = refuse  # type: ignore[method-assign]
    with pytest.raises(OSError):
        app.state.archiver.archive(sid)
    assert app.state.archiver.archive_store.get(sid) is None and app.state.sessions.repo.get(sid)


def test_only_opencode_escalates_of_the_shipped_runtimes_and_a_bad_stop_turns_it_off(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    escalating = {name for name, rt in load_runtimes(None).items() if rt.config.stop and rt.config.stop.escalate}
    assert escalating == {"opencode"}  # Claude Code and Codex: the hangup only, as before
    (tmp_path / "shell.toml").write_text(
        'name = "shell"\nbinary = "sh"\n[stop]\ngrace_seconds = 600\nescalate = true\n'
    )
    loaded = load_runtimes(tmp_path)
    assert loaded["shell"].config.stop is None and "ignoring [stop] in runtime file shell.toml" in caplog.text


def test_when_the_entry_cannot_be_taken_back_either_the_close_error_is_raised_and_logged(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = make_app()
    sid = _start(app, tmux, tmp_path)

    def refuse(socket: str, name: str) -> None:
        raise OSError("tmux did not answer")

    def broken(session_id: str) -> None:
        raise RuntimeError("database is locked")

    tmux.kill_session = refuse  # type: ignore[method-assign]
    app.state.archiver.archive_store.delete = broken
    with pytest.raises(OSError, match="tmux did not answer"):  # the close's error, not the delete's
        app.state.archiver.archive(sid)
    assert f"session {sid}: its pane did not close, and its archived entry stays" in caplog.text
    assert app.state.sessions.repo.get(sid)  # still live


def test_only_the_agent_is_ended_never_what_it_started_to_outlive_it(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    """The pane runs a wrapper (node) that runs the agent (`claude`), which started `nohup ./server &`: the
    server is the owner's, and goes on; the agent and the wrapper between it and the pane end."""
    app = make_app()
    agent, server = CHILD_PID, CHILD_PID + 1
    reaper = FakeReaper(
        {PANE_PID: "ignores", agent: "ignores", server: "ignores"},
        names={PANE_PID: ("node",), server: ("server", "nohup")},
        parents={server: agent},
    )
    _escalating(app, reaper)
    app.state.sessions.terminate(_start(app, tmux, tmp_path))
    signalled = {pid for pid, _ in reaper.sent}
    assert signalled == {PANE_PID, agent} and server in reaper.table


def test_a_pane_where_nothing_runs_as_its_binary_gets_the_hangup_only(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = make_app()
    reaper = FakeReaper({PANE_PID: "ignores", CHILD_PID: "ignores"}, names={PANE_PID: ("bash",), CHILD_PID: ("vim",)})
    _escalating(app, reaper)
    sid = _start(app, tmux, tmp_path)
    with caplog.at_level(logging.INFO, logger="muxtower.sessions"):
        app.state.sessions.terminate(sid)
    assert reaper.sent == [] and reaper.sleeps == 0
    said = [r.getMessage() for r in caplog.records if "no process runs as" in r.getMessage()]
    assert said == [f"session {sid}: no process runs as claude (2 in its pane); hangup only"]  # no argv


def test_the_agent_is_found_by_its_executable_or_its_argv0() -> None:
    from muxtower.sessions.stopping import agent_of

    family = [
        Proc(1, 1.0, 0, ("bash",)),
        Proc(2, 2.0, 1, ("node",)),  # a wrapper: kept, as the agent's ancestor in the pane
        Proc(3, 3.0, 2, (".opencode-real", "opencode")),  # argv[0] says it
        Proc(4, 4.0, 3, ("rg",)),  # a tool it started: not the agent's
    ]
    assert [p.pid for p in agent_of(family, "/usr/local/bin/opencode")] == [1, 2, 3]
    assert agent_of(family, "claude") == []
