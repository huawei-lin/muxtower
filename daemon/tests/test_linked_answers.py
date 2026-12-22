"""Answers and messages over a link (plan commit 13): the phone's approve, deny, answers, Stop and messages go to
a linked pane's own server, as it lists its requests now; a message waits on our side while the session works.
Everything is faked: no OpenCode runs, no socket is opened."""

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict, Invalid, NotFound, Unavailable
from muxtower.runtimes.models import AgentState
from muxtower.sessions.linking import TURN_START_SECONDS
from muxtower.sessions.models import HeldInputDelivery
from muxtower.sources import linked as linked_registry
from muxtower.sources.linked import LinkedProtocol
from muxtower.sources.opencode.actions import ANSWERED_ELSEWHERE, SESSION_GONE, OpenCodeActions
from muxtower.sources.opencode.link import LinkState
from muxtower.sources.opencode.state import OpenCodeTracker
from muxtower.terminal.models import ImageInput, SendInput
from tests.fakes import FakeTmux
from tests.test_linked_state import RUNTIME, _linker, created, ev, permission, status

QUESTION = {
    "id": "que_1", "sessionID": "ses_a",
    "questions": [
        {"question": "Which?", "options": [{"label": "A"}, {"label": "B"}], "custom": False},
        {"question": "And?", "options": [{"label": "X"}], "multiple": True},
    ],
}  # fmt: skip
PERMISSION = {"id": "per_1", "sessionID": "ses_a", "permission": "bash", "patterns": ["ls"]}


@pytest.fixture
def linked_app(make_app: Callable[..., FastAPI], tmp_path: Path) -> FastAPI:
    (tmp_path / "config" / "runtimes").mkdir(parents=True)
    (tmp_path / "config" / "runtimes" / "linked.toml").write_text(RUNTIME)
    return make_app()


class Server:
    """An OpenCode server as its clients see it: pending requests listed, every request recorded."""

    def __init__(self) -> None:
        self.permissions: list[dict[str, Any]] = [PERMISSION]
        self.questions: list[dict[str, Any]] = [QUESTION]
        self.sessions: list[dict[str, Any]] = [{"id": "ses_a", "time": {"updated": 1}}]  # its root sessions
        self.sent: list[tuple[str, str, object]] = []
        self.missing: set[str] = set()  # paths answered 404
        self.failing: str | None = None  # a path whose request goes out and gets no answer
        self.clients = 0

    def client(self, port: int, username: str, password: str) -> "Server":
        self.clients += 1
        return self

    def request(self, method: str, path: str, body: object = None, timeout: float = 5) -> Any:
        self.sent.append((method, path, body))
        if path in self.missing:
            raise NotFound("not found on the agent's server")
        if path == self.failing:
            raise Unavailable("the agent's server did not answer in time")
        answers: dict[str, Any] = {
            "/permission": self.permissions, "/question": self.questions,
            "/session?roots=true&limit=20": self.sessions, "/session/status": {},
        }  # fmt: skip
        return answers.get(path) if method == "GET" else None

    def close(self) -> None:
        return None

    def posts(self) -> list[tuple[str, object]]:
        return [(path, body) for method, path, body in self.sent if method == "POST"]


# --- the actions ---------------------------------------------------------------------------------------------------


def test_a_permission_is_answered_once_by_default() -> None:
    server, actions = Server(), OpenCodeActions()
    assert actions.approve(server, "per_1", None, None) == "once"
    assert actions.approve(server, "per_1", "always", None) == "always"
    assert server.posts() == [
        ("/permission/per_1/reply", {"reply": "once"}),
        ("/permission/per_1/reply", {"reply": "always"}),
    ]
    for option, answers in (("never", None), (None, [["A"]])):
        with pytest.raises(Invalid):
            actions.approve(server, "per_1", option, answers)
    actions.deny(server, "per_1")
    assert server.posts()[-1] == ("/permission/per_1/reply", {"reply": "reject"})


def test_a_question_s_answers_are_checked_before_anything_is_sent() -> None:
    server, actions = Server(), OpenCodeActions()
    for answers in ([["A"]], [["C"], ["X"]], [["A", "B"], ["X"]], [[], ["X"]], None):
        with pytest.raises(Invalid):
            actions.approve(server, "que_1", None, answers)
    assert server.posts() == []
    assert actions.approve(server, "que_1", None, [["A"], ["X", "free text"]]) is None
    assert server.posts() == [("/question/que_1/reply", {"answers": [["A"], ["X", "free text"]]})]
    actions.deny(server, "que_1")
    assert server.posts()[-1] == ("/question/que_1/reject", None)


def test_the_owner_s_own_words_join_their_question_s_answers() -> None:
    server, actions = Server(), OpenCodeActions()
    for custom in ({}, {"custom": True}):  # absent: it takes free text, given either way
        server.questions = [{**QUESTION, "questions": [{"question": "Which?", "options": [{"label": "A"}], **custom}]}]
        actions.approve(server, "que_1", None, [["fig jam"]])
        actions.approve(server, "que_1", None, None, [" fig jam "])
        assert [body for _, body in server.posts()[-2:]] == [{"answers": [["fig jam"]]}] * 2
        for answers, typed in ([["A"]], ["fig"]), (None, ["a\nb"]), (None, ["fig", None]), ([[], []], ["fig"]):
            with pytest.raises(Invalid):  # one answer only; one line; one entry a question
                actions.approve(server, "que_1", None, answers, typed)
    server.questions = [QUESTION]
    sent = len(server.posts())
    for answers, typed in ([["fig"], ["X"]], None), ([[], ["X"]], ["fig", None]):  # `custom` is false for the first
        with pytest.raises(Invalid):
            actions.approve(server, "que_1", None, answers, typed)
    with pytest.raises(Invalid):
        actions.approve(server, "per_1", None, None, ["fig"])
    assert len(server.posts()) == sent
    actions.approve(server, "que_1", None, [["A"], ["X"]], [None, "fig"])
    assert server.posts()[-1] == ("/question/que_1/reply", {"answers": [["A"], ["X", "fig"]]})


def test_a_request_gone_is_answered_elsewhere_and_nothing_is_sent() -> None:
    server, actions = Server(), OpenCodeActions()
    server.permissions = []
    with pytest.raises(Conflict, match=ANSWERED_ELSEWHERE):
        actions.approve(server, "per_1", None, None)
    assert server.posts() == []
    server.permissions = [PERMISSION]
    server.missing = {"/permission/per_1/reply"}  # answered between the look and the answer
    with pytest.raises(Conflict, match=ANSWERED_ELSEWHERE):
        actions.approve(server, "per_1", None, None)


def test_a_session_gone_from_its_server_says_so_not_answered_elsewhere() -> None:
    server, actions = Server(), OpenCodeActions()
    server.missing = {"/session/ses_gone/prompt_async", "/session/ses_gone/abort"}  # deleted in OpenCode
    with pytest.raises(Conflict, match=r"no longer on the agent's server") as prompted:
        actions.prompt(server, "ses_gone", "hello", None)
    with pytest.raises(Conflict, match=r"no longer on the agent's server"):
        actions.abort(server, "ses_gone")
    assert str(prompted.value.args[0]) == SESSION_GONE and ANSWERED_ELSEWHERE not in SESSION_GONE


def test_abort_and_a_message_with_an_image() -> None:
    server, actions = Server(), OpenCodeActions()
    actions.abort(server, "ses_a")
    actions.prompt(server, "ses_a", "Look at this", [ImageInput(media_type="image/png", data="aGk=")])
    assert server.posts() == [
        ("/session/ses_a/abort", None),
        ("/session/ses_a/prompt_async", {"parts": [
            {"type": "text", "text": "Look at this"},
            {"type": "file", "mime": "image/png", "filename": "image-1.png", "url": "data:image/png;base64,aGk="},
        ]}),  # no model, no agent: the TUI's own choice stays
    ]  # fmt: skip


def _pane(tmux: FakeTmux, session_id: str) -> Any:
    return next(p for p in tmux.panes.values() if p.tmux_env.get("MUXTOWER_SESSION_ID") == session_id)


# --- through the directory -------------------------------------------------------------------------------------------


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Server:
    fake = Server()
    protocol = LinkedProtocol("opencode", "--hostname", fake.client, OpenCodeTracker, OpenCodeActions)  # type: ignore[arg-type]
    monkeypatch.setitem(linked_registry.LINKED_PROTOCOLS, "opencode", protocol)
    return fake


def _up(app: FastAPI, tmux: FakeTmux, tmp_path: Path, *events: Any) -> tuple[str, Any]:
    """A linked pane whose link is up, after `events`; (its id, the link)."""
    published: list[str] = []
    linker, session_id = _linker(app, tmux, tmp_path, published)
    linker._start(app.state.sessions.repo.get(session_id), 4096, "pw")
    link = linker._links[session_id].link
    link._set(LinkState.UP)
    for event in events:
        link.on_event(event)
    return session_id, link


def test_approve_and_deny_go_to_the_server(linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server) -> None:
    session_id, link = _up(
        linked_app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"), permission("per_1", "ses_a")
    )
    directory = linked_app.state.directory
    view = directory.get(session_id)
    assert view.state == AgentState.NEEDS_PERMISSION
    assert [o.key for o in view.pending.options] == ["once", "always", "reject"]
    result = directory.approve(session_id, None)
    assert (result.state, result.option) == (AgentState.BUSY, "once")
    assert server.posts() == [("/permission/per_1/reply", {"reply": "once"})]
    with pytest.raises(Conflict):  # forgotten once answered: not answered twice before its reply event
        directory.approve(session_id, None)
    server.permissions = [{**PERMISSION, "id": "per_2"}]
    link.on_event(permission("per_2", "ses_a"))
    directory.deny(session_id)
    assert server.posts()[-1] == ("/permission/per_2/reply", {"reply": "reject"})
    assert _pane(tmux, session_id).sent == []  # nothing typed into the pane


def test_the_owner_s_own_words_need_the_request_they_are_for(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    asked = ev("question.asked", **QUESTION)
    session_id, _ = _up(linked_app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"), asked)
    directory = linked_app.state.directory
    with pytest.raises(Invalid, match="expected"):
        directory.approve(session_id, None, [["A"], []], typed=[None, "fig"])
    with pytest.raises(Conflict):
        directory.approve(session_id, None, [["A"], []], expected="que_0", typed=[None, "fig"])
    assert server.posts() == []
    directory.approve(session_id, None, [["A"], []], expected="que_1", typed=[None, "fig"])
    assert server.posts() == [("/question/que_1/reply", {"answers": [["A"], ["fig"]]})]


def test_an_answer_found_gone_says_so_and_reads_the_server_again(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    session_id, _ = _up(
        linked_app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"), permission("per_1", "ses_a")
    )
    server.permissions, server.questions = [], []
    with pytest.raises(Conflict, match=ANSWERED_ELSEWHERE):
        linked_app.state.directory.approve(session_id, None)
    assert ("GET", "/session/status", None) in server.sent  # resynced
    assert linked_app.state.directory.get(session_id).state == AgentState.IDLE


def test_every_action_checks_the_listener_first(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    session_id, link = _up(linked_app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"))
    link.owner = lambda port: False  # another process holds the port now
    made = server.clients
    with pytest.raises(Unavailable):
        linked_app.state.directory.interrupt(session_id)
    assert server.clients == made  # no client made: no credentials sent
    link._set(LinkState.DOWN)
    with pytest.raises(Unavailable):
        link.call(lambda client: None)


def test_stop_aborts_the_session_at_work_and_nothing_when_idle(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    session_id, link = _up(linked_app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"))
    directory = linked_app.state.directory
    assert directory.get(session_id).capabilities.interrupt  # linked: its server's abort
    assert directory.interrupt(session_id) == AgentState.BUSY
    assert server.posts() == [("/session/ses_a/abort", None)]
    link.on_event(status("ses_a", "idle"))
    assert directory.interrupt(session_id) == AgentState.IDLE
    assert server.posts() == [("/session/ses_a/abort", None)]  # idempotent: nothing sent
    link.on_event(created("ses_child", parent="ses_a"))
    link.on_event(status("ses_child", "busy"))  # only a subagent works
    directory.interrupt(session_id)
    assert server.posts()[-1] == ("/session/ses_child/abort", None)


def test_a_message_goes_at_once_while_idle_and_waits_while_it_works(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    session_id, link = _up(
        linked_app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"), status("ses_a", "idle")
    )
    directory = linked_app.state.directory
    assert directory.send_or_hold(session_id, SendInput(text="first")) is False
    assert server.posts() == [("/session/ses_a/prompt_async", {"parts": [{"type": "text", "text": "first"}]})]
    link.on_event(status("ses_a", "busy"))
    assert directory.send_or_hold(session_id, SendInput(text="second")) is True
    assert directory.send_or_hold(session_id, SendInput(text="third")) is True
    view = directory.get(session_id)
    assert [h.delivery for h in view.held_inputs] == [HeldInputDelivery.AUTO] * 2
    assert directory.send_if_no_dialog(session_id, SendInput(text="a teammate's")) is False
    directory.deliver_held()
    assert len(server.posts()) == 1  # still working: nothing sent
    link.on_event(status("ses_a", "idle"))
    directory.deliver_held()
    assert server.posts()[-1][1] == {"parts": [{"type": "text", "text": "second"}]}
    directory.deliver_held()
    assert len(server.posts()) == 2  # one at a time: the next waits for the turn it started to end
    link.on_event(status("ses_a", "busy"))
    link.on_event(status("ses_a", "idle"))
    directory.deliver_held()
    assert server.posts()[-1][1] == {"parts": [{"type": "text", "text": "third"}]}
    assert directory.get(session_id).held_inputs == []


def test_the_first_message_of_a_fresh_tui_is_typed_in_and_the_link_takes_its_session(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    """A phone-started OpenCode shows no session until its first message: that one goes into the TUI (which
    starts the session it shows), the next waits for its turn, and the link knows the session from then on."""
    session_id, link = _up(linked_app, tmux, tmp_path)
    linker, directory = linked_app.state.sessions.linker, linked_app.state.directory
    server.permissions, server.questions = [], []
    server.sessions = [{"id": "ses_other", "time": {"updated": 9}}]  # another pane's, in the project's database
    linker._read_again(session_id, linker._links[session_id])  # as on connecting
    assert linker.current(session_id) is None  # an idle TUI with nothing open yet; ses_other not taken
    record = linked_app.state.sessions.repo.get(session_id)
    assert record.agent_id is None and directory.get(session_id).remote_id is None  # nor archived as its own
    assert directory.get(session_id).state == AgentState.IDLE
    assert directory.send_or_hold(session_id, SendInput(text="hello")) is False  # sent, not held
    assert ("text", "hello") in _pane(tmux, session_id).sent and server.posts() == []
    assert directory.send_or_hold(session_id, SendInput(text="and then")) is True  # waits for that turn
    link.on_event(created("ses_a"))  # the TUI started its session
    link.on_event(status("ses_a", "busy"))
    assert linker.current(session_id) == "ses_a" and directory.get(session_id).remote_id == "ses_a"
    assert linked_app.state.sessions.repo.get(session_id).agent_id == "ses_a"  # what its archive reads
    link.on_event(status("ses_a", "idle"))
    directory.deliver_held()
    assert server.posts() == [("/session/ses_a/prompt_async", {"parts": [{"type": "text", "text": "and then"}]})]


def test_unlinked_it_is_the_pane_s_as_before(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    session_id, link = _up(linked_app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"))
    link._set(LinkState.DOWN)  # withdrawn
    directory = linked_app.state.directory
    assert not directory.get(session_id).capabilities.interrupt  # no TOML steps, no link
    directory.send_input(session_id, SendInput(text="typed"))
    assert server.posts() == []
    assert ("text", "typed") in _pane(tmux, session_id).sent


def test_the_answering_does_not_break_the_screen_path_for_others(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    assert app.state.sessions.linker is not None
    assert app.state.directory._linker("no-such") is None


def test_a_message_whose_turn_never_starts_holds_the_next_only_so_long(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    session_id, _ = _up(linked_app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"), status("ses_a", "idle"))
    directory, linker = linked_app.state.directory, linked_app.state.sessions.linker
    now = [100.0]
    linker.clock = lambda: now[0]
    directory.send_or_hold(session_id, SendInput(text="first"))
    assert directory.send_or_hold(session_id, SendInput(text="second")) is True  # its turn has not begun yet
    directory.deliver_held()
    assert len(server.posts()) == 1
    now[0] += TURN_START_SECONDS + 1  # the server never started one
    directory.deliver_held()
    assert server.posts()[-1][1] == {"parts": [{"type": "text", "text": "second"}]}


def _held_two(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> tuple[str, Any]:
    """A linked session at work with "second" and "third" held, then idle."""
    session_id, link = _up(app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"))
    directory = app.state.directory
    directory.send_or_hold(session_id, SendInput(text="second"))
    directory.send_or_hold(session_id, SendInput(text="third"))
    link.on_event(status("ses_a", "idle"))
    return session_id, link


def _texts(app: FastAPI, session_id: str) -> list[str | None]:
    directory = app.state.directory
    with directory._held_lock:
        return [item.body.text for item in directory._held.get(session_id, {}).values()]


def test_a_held_message_nothing_was_sent_of_goes_back_at_the_head(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    session_id, link = _held_two(linked_app, tmux, tmp_path)
    link.owner = lambda port: False  # the check fails before any request: nothing sent
    linked_app.state.directory.deliver_held()
    assert server.posts() == []
    assert _texts(linked_app, session_id) == ["second", "third"]  # in its place, first
    assert linked_app.state.directory.get(session_id).unsent is None
    link.owner = lambda port: True
    linked_app.state.directory.deliver_held()
    assert server.posts()[-1][1] == {"parts": [{"type": "text", "text": "second"}]}


def test_a_held_message_whose_send_failed_is_said_unsent_and_sent_again_by_the_owner(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server, caplog: pytest.LogCaptureFixture
) -> None:
    session_id, _ = _held_two(linked_app, tmux, tmp_path)
    directory = linked_app.state.directory
    server.failing = "/session/ses_a/prompt_async"  # the request went out; no answer came back
    directory.deliver_held()
    assert _texts(linked_app, session_id) == ["third"]  # not tried again by itself: it may have arrived
    unsent = directory.get(session_id).unsent
    assert unsent is not None
    assert "second" not in caplog.text
    server.failing = None
    directory.resolve_unsent(session_id, unsent.id, send=True)
    assert server.posts()[-1][1] == {"parts": [{"type": "text", "text": "second"}]}
    assert directory.get(session_id).unsent is None
    server.failing = "/session/ses_a/prompt_async"
    directory._takes_message = lambda sid: True  # as if its turn had begun and ended
    directory.deliver_held()
    dropped = directory.get(session_id).unsent
    assert dropped is not None
    directory.resolve_unsent(session_id, dropped.id, send=False)  # let go
    assert directory.get(session_id).unsent is None
    with pytest.raises(NotFound):
        directory.resolve_unsent(session_id, dropped.id, send=True)


def test_an_opencode_from_before_the_link_runs_on_its_screen_quietly(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Panes that were running when the link came (started without `--port`, or not by muxtower) have no link
    file and no server: never linked, relaunched or retried, nothing logged; their screen says their state."""
    from muxtower.sessions.models import CreateSession, StateSource
    from tests import screens

    app = make_app()
    sessions, directory = app.state.sessions, app.state.directory
    sessions.linker.launched = lambda record, password: None  # as an older release started it: no link file
    started = sessions.create(CreateSession(runtime="opencode", cwd=str(tmp_path), name="Plan the launch"))
    adopted = tmux.add_pane("default", "work", "opencode")  # one muxtower did not start
    pane = next(p for p in tmux.panes.values() if p.info.session_name == started.tmux_session)
    pane.screen = adopted.screen = screens.OPENCODE_IDLE
    with caplog.at_level(logging.DEBUG, logger="muxtower"):
        for _ in range(3):
            app.state.monitor.tick()
            assert sessions.linker.relink() == 0
    listed = {s.id: s for s in directory.list()}
    assert len(listed) == 2 and not sessions.linker._links
    for session in listed.values():
        assert sessions.link_files.load(session.id) is None
        assert (session.state, session.state_source) == (AgentState.IDLE, StateSource.SCREEN)
        assert not session.capabilities.interrupt and session.remote_id is None
    directory.send_input(started.id, SendInput(text="typed"))  # into its terminal, as before the link
    assert ("text", "typed") in pane.sent
    assert [r for r in caplog.records if r.levelno >= logging.INFO and "link" in r.getMessage()] == []


def test_after_muxtower_restarts_a_pane_keeps_its_own_session_not_the_newest(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    session_id, link = _up(linked_app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"))
    linker, sessions = linked_app.state.sessions.linker, linked_app.state.sessions
    assert sessions.repo.get(session_id).agent_id == "ses_a"
    server.permissions, server.questions = [], []
    server.sessions = [{"id": "ses_a", "time": {"updated": 1}}, {"id": "ses_b", "time": {"updated": 9}}]
    linker._start(sessions.repo.get(session_id), 4096, "pw")  # relinked: a new tracker, from its record
    linker._read_again(session_id, linker._links[session_id])
    assert linker.current(session_id) == "ses_a"  # not ses_b, newer but another pane's


@pytest.mark.parametrize("flag", [True, False])
def test_a_slash_command_goes_through_the_tui_where_its_runtime_says(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, server: Server, flag: bool
) -> None:
    """OpenCode's /compact, /new are its TUI's, not its server's: typed in, never sent to the model as a prompt."""
    (tmp_path / "config" / "runtimes").mkdir(parents=True)
    head = "slash_via_terminal = true\n" if flag else ""
    (tmp_path / "config" / "runtimes" / "linked.toml").write_text(head + RUNTIME)
    app = make_app()
    session_id, link = _up(app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"), status("ses_a", "idle"))
    directory, pane = app.state.directory, _pane(tmux, session_id)
    assert directory.send_or_hold(session_id, SendInput(text="/compact")) is False
    if flag:
        assert ("text", "/compact") in pane.sent and server.posts() == []
    else:  # a runtime that does not say so: over the link, as before
        assert server.posts()[-1][0] == "/session/ses_a/prompt_async"
        return
    link.on_event(status("ses_a", "busy"))  # its turn (the compaction) began
    assert directory.send_or_hold(session_id, SendInput(text="/model gpt-5")) is True  # held while it works
    link.on_event(status("ses_a", "idle"))
    directory.deliver_held()
    assert ("text", "/model gpt-5") in pane.sent and server.posts() == []
    link.on_event(status("ses_a", "busy"))  # the server shows activity again: messages go over the link
    link.on_event(status("ses_a", "idle"))
    # A path is no command (the app's rule: one word after the slash): it goes to the model.
    directory.send_or_hold(session_id, SendInput(text="/etc/hosts: why is localhost listed twice?"))
    assert server.posts() == [
        (
            "/session/ses_a/prompt_async",
            {"parts": [{"type": "text", "text": "/etc/hosts: why is localhost listed twice?"}]},
        )
    ]


def test_the_slash_rule_is_the_app_s() -> None:
    """`isSlashCommand` (app/src/lib/slash-command.ts): one word after the slash, then a space or the end."""
    from muxtower.slash.service import parse

    assert parse("/compact") == ("compact", "/compact") and parse("  /model opus ")[0] == "model"  # type: ignore[index]
    for text in ("/etc/hosts: why?", "/usr/bin/env", "//compact", "/", "hello /compact", "compact"):
        assert parse(text) is None, text
    assert parse("/etc: why") is not None  # one word, then a space: a command, in the app too


def _slash_app(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> tuple[FastAPI, str, Any]:
    (tmp_path / "config" / "runtimes").mkdir(parents=True)
    (tmp_path / "config" / "runtimes" / "linked.toml").write_text("slash_via_terminal = true\n" + RUNTIME)
    app = make_app()
    session_id, link = _up(app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"), status("ses_a", "idle"))
    return app, session_id, link


def test_after_a_slash_new_the_next_message_goes_to_the_tui_not_the_old_session(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    """/new switches the TUI's session without a word to the server: muxtower must not send on to the old one."""
    app, session_id, link = _slash_app(make_app, tmux, tmp_path)
    directory, pane = app.state.directory, _pane(tmux, session_id)
    assert directory.send_or_hold(session_id, SendInput(text="/new")) is False
    assert directory.send_or_hold(session_id, SendInput(text="hello")) is False  # typed: into the new one
    assert ("text", "/new") in pane.sent and ("text", "hello") in pane.sent and server.posts() == []
    link.on_event(created("ses_new"))  # the TUI started the session "hello" made
    link.on_event(status("ses_new", "busy"))
    assert app.state.directory.get(session_id).remote_id == "ses_new"
    link.on_event(status("ses_new", "idle"))
    assert directory.send_or_hold(session_id, SendInput(text="and then")) is False
    assert server.posts() == [("/session/ses_new/prompt_async", {"parts": [{"type": "text", "text": "and then"}]})]


def test_after_a_slash_model_the_next_message_is_typed_then_the_link_follows(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    app, session_id, link = _slash_app(make_app, tmux, tmp_path)
    directory, pane = app.state.directory, _pane(tmux, session_id)
    directory.send_or_hold(session_id, SendInput(text="/model gpt-5"))
    assert directory.send_or_hold(session_id, SendInput(text="go on")) is False
    assert ("text", "go on") in pane.sent and server.posts() == []
    assert directory.send_or_hold(session_id, SendInput(text="then this")) is True  # waits for that turn
    link.on_event(status("ses_a", "busy"))  # its turn: the same session works
    link.on_event(status("ses_a", "idle"))
    directory.deliver_held()
    assert server.posts() == [("/session/ses_a/prompt_async", {"parts": [{"type": "text", "text": "then this"}]})]
