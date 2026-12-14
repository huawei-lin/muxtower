"""start_session never reports failure for a session that exists, and the same start asked again (a caller
that took the first for failed) returns the session it made instead of a second one."""

import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest

from muxtower.errors import Invalid, Unavailable
from muxtower.mcp import reach
from muxtower.mcp.caller import CALLER, Caller
from muxtower.mcp.session_tools import SessionTools, StartArgs
from muxtower.sessions.models import CreateSession, Session
from tests.test_notify_text import session as session_view


class Hub:
    """A launcher whose agents take `slow` seconds to come up, and the sessions it made."""

    def __init__(self, slow: float = 0.0) -> None:
        self.slow = slow
        self.made: dict[str, Session] = {}
        self.audit: list[tuple[str, str, str | None, str | None]] = []
        self.local = self  # its runtimes, for the shell-prefix check on a prompt: none known here

    def resolve_runtime(self, name: str) -> Any:
        raise Invalid(f"unknown runtime {name!r}")

    def create(self, request: CreateSession) -> Session:
        time.sleep(self.slow)
        session = session_view(id=f"s{len(self.made) + 1}", name=request.name or "web", cwd=request.cwd or "")
        self.made[session.id] = session
        return session

    def get(self, session_id: str) -> Session:
        return self.made[session_id]

    def find(self, session_id: str) -> Session | None:  # who a caller is, for the head on its prompt
        return self.made.get(session_id)

    def update(self, session_id: str, patch: Any) -> Session:
        self.made[session_id].name = patch.name
        return self.made[session_id]

    def tools(self, teams: Any = None) -> SessionTools:
        tools = SessionTools(self, self, "nas", lambda: [], teams)  # type: ignore[arg-type]
        tools.audit = SimpleNamespace(record=lambda *a: self.audit.append(a))  # type: ignore[assignment]
        return tools


ASKED = StartArgs(cwd="/srv/crawler", name="crawler 迁移", prompt="先回答我交接方式。" * 40, machine="nas")


def test_the_same_start_asked_again_returns_the_session_it_made() -> None:
    hub = Hub()
    tools = hub.tools()
    first = tools.start_session(ASKED)
    again = tools.start_session(ASKED)
    assert first.startswith("Started crawler 迁移 (s1) on nas")
    assert again.startswith("Already started crawler 迁移 (s1)") and len(hub.made) == 1
    assert [a[3].split(" outcome=")[1].split(" ")[0] for a in hub.audit if a[3]] == ["started", "already"]
    assert hub.audit[0][1:3] == ("mcp:start_session", "s1")
    assert "machine=nas cwd=/srv/crawler" in (hub.audit[0][3] or "")
    other = tools.start_session(ASKED.model_copy(update={"prompt": "something else"}))
    assert other.startswith("Started") and len(hub.made) == 2  # other arguments: another start


def test_started_and_already_started_report_the_display_folder() -> None:
    class SpelledHub(Hub):
        def get(self, session_id: str) -> Session:
            return super().get(session_id).model_copy(update={"folder_cwd": "/home/dev/projects/web"})

    tools = SpelledHub().tools()
    args = StartArgs(cwd="/disk/web")
    assert tools.start_session(args).startswith("Started web (s1) on nas in /home/dev/projects/web.")
    assert tools.start_session(args).startswith("Already started web (s1) on nas in /home/dev/projects/web:")


def test_a_key_given_makes_the_start_the_same_and_it_lapses() -> None:
    hub = Hub()
    tools = hub.tools()
    now = [100.0]
    tools.clock = lambda: now[0]
    tools.start_session(StartArgs(cwd="/srv", idempotency_key="k1", prompt="one"))
    assert tools.start_session(StartArgs(cwd="/srv", idempotency_key="k1", prompt="two")).startswith("Already")
    now[0] += 121  # past two minutes: a new start
    assert tools.start_session(StartArgs(cwd="/srv", idempotency_key="k1", prompt="two")).startswith("Started")
    assert len(hub.made) == 2


def test_another_caller_with_the_same_arguments_starts_its_own() -> None:
    hub = Hub()
    tools = hub.tools()
    CALLER.set(Caller("session a", "a"))
    tools.start_session(ASKED)
    CALLER.set(Caller("session b", "b"))
    assert tools.start_session(ASKED).startswith("Started") and len(hub.made) == 2


def test_a_slow_agent_still_gets_one_session_and_no_error_when_asked_twice_at_once() -> None:
    hub = Hub(slow=0.3)
    tools = hub.tools()
    answers: list[str] = []
    callers = [threading.Thread(target=lambda: answers.append(tools.start_session(ASKED))) for _ in range(2)]
    for t in callers:
        t.start()
    for t in callers:
        t.join()
    assert len(hub.made) == 1 and sorted(a.split(" ")[0] for a in answers) == ["Already", "Started"]


def test_what_fails_after_it_runs_is_said_not_raised() -> None:
    def broken(*_: Any) -> None:
        raise RuntimeError("team store busy")

    teams = SimpleNamespace(set_role=broken, set_project=broken, member=broken, resumed=broken)
    hub = Hub()
    text = hub.tools(teams).start_session(ASKED.model_copy(update={"role": "dev", "project": "x/y"}))
    assert text.startswith("Started crawler 迁移 (s1)")
    assert "NOTE: its role was not set (team store busy)" in text and "NOTE: its project was not set" in text


class Teams:
    """A team store that keeps what it is told, refusing a role as the real one does when told to."""

    def __init__(self, refuse_role: bool = False) -> None:
        self.refuse_role = refuse_role
        self.role: tuple[str, str | None] | None = None
        self.project: str | None = None

    def set_role(self, _id: str, role: str, note: str | None) -> None:
        if self.refuse_role:
            raise RuntimeError("a role is longer than 200 characters")
        self.role = (role, note)

    def set_project(self, _id: str, project: str) -> None:
        self.project = project

    def join(self, _id: str, project: str) -> None:  # set or kept automatic: this store keeps it either way
        self.project = project

    def member(self, _: Any) -> SimpleNamespace:
        return SimpleNamespace(role=self.role[0] if self.role else None, project=self.project or "crawler")


def test_a_role_that_cannot_be_set_costs_the_project_nothing() -> None:
    teams = Teams(refuse_role=True)
    text = Hub().tools(teams).start_session(ASKED.model_copy(update={"role": "dev", "project": "acme/crawler"}))
    assert teams.project == "acme/crawler" and "project acme/crawler" in text
    assert "NOTE: its role was not set" in text and "project was not set" not in text


def test_a_role_too_long_for_one_is_the_role_and_its_note() -> None:
    from muxtower.teams.service import NOTE_CHARS, ROLE_CHARS

    teams = Teams()
    long = "crawler worker — " + "moves the crawler to the new queue, keeps its tests green, reports to the lead " * 4
    text = Hub().tools(teams).start_session(ASKED.model_copy(update={"role": long, "project": "acme/crawler"}))
    assert teams.role is not None
    role, note = teams.role
    assert role == "crawler worker" and note is not None and note.startswith("moves the crawler")
    assert len(note) <= NOTE_CHARS and teams.project == "acme/crawler"
    assert f"its role was longer than {ROLE_CHARS} characters: its role is 'crawler worker'" in text
    short = Teams()
    Hub().tools(short).start_session(ASKED.model_copy(update={"role": "x " * 90 + "end"}))
    assert short.role == (("x " * 90 + "end"), None)  # 183 characters: a role as it is


def test_a_note_comes_with_the_role_and_before_a_long_roles_rest() -> None:
    from muxtower.teams.service import NOTE_CHARS, ROLE_CHARS

    teams = Teams()
    Hub().tools(teams).start_session(ASKED.model_copy(update={"role": "g2 worker", "note": "builds the  glasses app"}))
    assert teams.role == ("g2 worker", "builds the glasses app")
    both = Teams()
    long = "crawler worker — " + "moves the crawler to the new queue " * 6
    text = Hub().tools(both).start_session(ASKED.model_copy(update={"role": long, "note": "reports to the lead"}))
    assert both.role is not None and both.role[0] == "crawler worker"
    assert (both.role[1] or "").startswith("reports to the lead; moves the crawler to the new queue")
    assert f"its role was longer than {ROLE_CHARS} characters" in text and "after the note given" in text
    cut = Teams()
    text = Hub().tools(cut).start_session(ASKED.model_copy(update={"role": long, "note": "n " * 200}))
    assert cut.role is not None and len(cut.role[1] or "") == NOTE_CHARS and (cut.role[1] or "").endswith("…")
    assert f"its note was cut to {NOTE_CHARS} characters" in text
    alone = Teams()
    alone.role = ("crawler worker", None)  # a resumed session's role, kept
    Hub().tools(alone).start_session(ASKED.model_copy(update={"note": "moves the crawler"}))
    assert alone.role == ("crawler worker", "moves the crawler")
    bare = Teams()  # a fresh session: a note alone is kept, and the start says it shows only with a role
    text = Hub().tools(bare).start_session(ASKED.model_copy(update={"note": "moves the crawler"}))
    assert bare.role == ("", "moves the crawler")
    assert "a note shows only with a role: give it one (set_role)" in text and "note was cut" not in text
    assert "note was cut" not in Hub().tools(Teams()).start_session(ASKED.model_copy(update={"role": "dev"}))


def test_a_node_asks_again_when_the_hubs_answer_is_lost_and_gets_the_same_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(reach, "RETRY_SECONDS", 0.0)
    hub = Hub(slow=0.1)
    hub_tools = hub.tools()
    lost = [True]

    def forward(name: str, arguments: dict[str, Any], session_id: str | None) -> str:
        token = CALLER.set(Caller("node silly", f"silly~{session_id}"))  # as the hub sees a node's session
        try:
            text = hub_tools.start_session(StartArgs.model_validate(arguments))
        finally:
            CALLER.reset(token)
        if lost[0]:  # started, but its answer never came back in time
            lost[0] = False
            raise Unavailable("nas did not answer in time")
        return text

    def here(_: StartArgs) -> str:
        raise AssertionError("started on the node instead")

    CALLER.set(Caller("session c1", "c1"))
    start = reach.starting_anywhere(here, forward, "silly")
    assert start(ASKED).startswith("Already started crawler 迁移 (s1)") and len(hub.made) == 1
    # The agent, told nothing, asks again itself: still the one session.
    assert start(ASKED).startswith("Already started") and len(hub.made) == 1


def test_a_node_that_cannot_reach_the_hub_says_it_may_have_started(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reach, "RETRY_SECONDS", 0.0)

    def forward(*_: Any) -> str:
        raise Unavailable("nas did not answer in time")

    start = reach.starting_anywhere(lambda _: "", forward, "silly")
    with pytest.raises(Unavailable, match="check list_sessions before trying again"):
        start(ASKED)
