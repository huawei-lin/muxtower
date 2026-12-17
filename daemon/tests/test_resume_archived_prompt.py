"""start_session resuming an archived muxtower session: it starts as it was (its machine, folder, agent and
options), and nothing asked of the start is dropped without a word. Its prompt goes as a task from the caller,
typed once the agent is first idle at its prompt; its name, role, note, project and notifications are set as
for a new session; what would start it otherwise (another agent, machine, permission mode or folder) is
refused before anything starts."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.errors import Invalid
from muxtower.mcp.caller import CALLER, Caller
from muxtower.mcp.session_tools import StartArgs
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import CreateSession
from tests import screens
from tests.fakes import FakePane, FakeTmux
from tests.test_resume_archived import AGENT, _archived, _transcript, claude  # noqa: F401 - claude: a fixture


@pytest.fixture
def lead(make_app: Callable[..., FastAPI], tmp_path: Path, claude: Path) -> Iterator[tuple[FastAPI, str]]:  # noqa: F811
    """An app and a live session (the lead) calling the tools as itself."""
    _transcript(claude, AGENT)
    app = make_app()
    made = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="lead"))
    app.state.teams.set_role(made.id, "tech lead", None)
    token = CALLER.set(Caller(f"session:{made.id}", made.id))
    try:
        yield app, made.id
    finally:
        CALLER.reset(token)


def _pane(app: FastAPI, tmux: FakeTmux, sid: str) -> FakePane:
    record = app.state.sessions.repo.get(sid)
    return tmux.panes[(record.pane.socket, record.pane.pane_id)]


def _typed(pane: FakePane) -> list[str]:
    return [text for kind, text in pane.sent if kind in ("text", "paste")]


def _shows(app: FastAPI, tmux: FakeTmux, sid: str, screen: str) -> None:
    _pane(app, tmux, sid).screen = screen
    app.state.monitor.tick()


def test_its_prompt_goes_as_a_task_once_it_is_idle_at_its_prompt(
    lead: tuple[FastAPI, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    app, _ = lead
    sid = _archived(app, tmp_path)
    text = app.state.mcp.session_tools.start_session(StartArgs(resume=sid, prompt="Add retries to the client."))
    assert f"({sid}) again" in text and "as it was." in text
    assert "NOTE: its prompt was sent as a task from you: it gets it once it is idle at its prompt." in text
    assert "Add retries" not in " ".join(_pane(app, tmux, sid).argv)  # never on its command line: a task
    tasks = app.state.team_tasks
    _shows(app, tmux, sid, screens.BUSY)  # its agent still loading its conversation
    assert app.state.directory.get(sid).state == AgentState.BUSY
    tasks.deliver()
    assert _typed(_pane(app, tmux, sid)) == []  # held: typed now, it could land in an agent not yet drawn
    _shows(app, tmux, sid, screens.IDLE)
    tasks.deliver()
    [sent] = _typed(_pane(app, tmux, sid))
    assert sent.startswith("[muxtower task from lead (tech lead")
    assert sent.endswith("] Add retries to the client.")


def test_a_resumed_session_that_never_says_idle_gets_its_prompt_after_a_while(
    lead: tuple[FastAPI, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    app, _ = lead
    tasks = app.state.team_tasks
    now = [1000.0]
    tasks.clock = lambda: now[0]
    sid = _archived(app, tmp_path)
    app.state.mcp.session_tools.start_session(StartArgs(resume=sid, prompt="Go on."))
    _shows(app, tmux, sid, screens.BUSY)
    tasks.deliver()
    assert _typed(_pane(app, tmux, sid)) == []
    now[0] += 121  # READY_SECONDS: then as any other task
    tasks.deliver()
    assert _typed(_pane(app, tmux, sid))[-1].endswith("] Go on.")


def test_its_name_role_note_project_and_notifications_are_set(lead: tuple[FastAPI, str], tmp_path: Path) -> None:
    app, _ = lead
    sid = _archived(app, tmp_path)
    text = app.state.mcp.session_tools.start_session(
        StartArgs(resume=sid, name="api again", role="api worker", note="the payment client", project="acme",
                  notify="needs")
    )  # fmt: skip
    assert "Role: api worker; project acme." in text and "NOTE" not in text
    session = app.state.directory.get(sid)
    assert session.name == "api again" and session.notify == "needs"
    member = app.state.teams.member(session)
    assert (member.role, member.note, member.project) == ("api worker", "the payment client", "acme")


@pytest.mark.parametrize(
    ("asked", "field"),
    [
        ({"runtime": "codex"}, "runtime"),
        ({"permission_mode": "plan"}, "permission_mode"),
        ({"cwd": "/srv/elsewhere"}, "cwd"),
    ],
)
def test_what_would_start_it_otherwise_is_refused_before_it_starts(
    lead: tuple[FastAPI, str], tmp_path: Path, asked: dict[str, str], field: str
) -> None:
    app, _ = lead
    sid = _archived(app, tmp_path)
    with pytest.raises(Invalid, match=f"an archived session resumes as it was: {field} can't be changed here"):
        app.state.mcp.session_tools.start_session(StartArgs(resume=sid, prompt="Go on.", **asked))
    assert app.state.directory.get(sid).archived_at is not None  # nothing started
    assert not app.state.team_tasks.recent([sid]).get(sid)  # nor any prompt queued


def test_another_machine_is_refused_and_its_own_as_given_is_fine(lead: tuple[FastAPI, str], tmp_path: Path) -> None:
    app, _ = lead
    tools = app.state.mcp.session_tools
    tools.machines = lambda: ["laptop"]
    sid = _archived(app, tmp_path)
    with pytest.raises(Invalid, match="machine can't be changed here"):
        tools.start_session(StartArgs(resume=sid, machine="laptop"))
    same = StartArgs(resume=sid, machine=tools.hub, runtime="claude", cwd=str(tmp_path) + "/")
    assert f"({sid}) again" in tools.start_session(same)  # what it was anyway: no reason to refuse
