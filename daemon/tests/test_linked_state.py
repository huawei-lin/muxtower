"""Linked state (plan commit 12): `LinkedEvent` and `apply_linked`, a live link's precedence in the merge, the
OpenCode tracker (the current session, its children folded in, pushes once per request, resync) and the linker
that carries a launch's password to its link. Everything is faked: no OpenCode runs, no socket is opened."""

import json
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.errors import NotFound
from muxtower.hooks.linked import LinkedEvent, LinkedKind, apply_linked
from muxtower.runtimes.models import AgentState, PendingQuestion, QuestionOption
from muxtower.runtimes.spec import Classification, load_runtimes
from muxtower.sessions.linking import Linker
from muxtower.sessions.live import HookState, ScreenState, merge
from muxtower.sessions.models import CreateSession, StateSource
from muxtower.sessions.turns import MIN_BUSY_SECONDS, SETTLE_SECONDS, TurnWatcher
from muxtower.sources.opencode.link import LinkState
from muxtower.sources.opencode.ports import Event, Resync
from muxtower.sources.opencode.state import OpenCodeTracker
from tests.fakes import FakeTmux
from tests.test_linked_base import LOOP, _proc

K = LinkedKind
ARGS = '["--port", "0", "--hostname", "127.0.0.1"]'
RUNTIME = f"""name = "linked"
binary = "agent"
[server]
protocol = "opencode"
args = {ARGS}
password_env = "AGENT_PASSWORD"
username = "opencode"
"""


# --- apply_linked ----------------------------------------------------------------------------------------------


def test_each_linked_event_makes_its_state() -> None:
    asked = [PendingQuestion(question="Which?", options=[QuestionOption(label="A")])]
    cases: list[tuple[LinkedEvent, AgentState]] = [
        (LinkedEvent(K.TURN_STARTED, detail="retrying (attempt 2)"), AgentState.BUSY),
        (
            LinkedEvent(K.PERMISSION_ASKED, request_id="per_1", tool_name="bash", detail="rm -rf build"),
            AgentState.NEEDS_PERMISSION,
        ),
        (LinkedEvent(K.QUESTION_ASKED, request_id="que_1", questions=asked), AgentState.NEEDS_ANSWER),
        (LinkedEvent(K.ANSWERED, request_id="per_1"), AgentState.BUSY),
        (LinkedEvent(K.ERROR, error="ProviderAuthError: no key"), AgentState.ERROR),
        (LinkedEvent(K.TURN_ENDED, last_message="Done."), AgentState.IDLE),
    ]  # fmt: skip
    state: HookState | None = None
    for event, expected in cases:
        state = apply_linked(state, event)
        assert state is not None
        assert state.state == expected, event
    assert state is not None
    assert state.last_message == "Done."
    started = apply_linked(None, cases[0][0])
    assert started is not None
    assert started.detail == "retrying (attempt 2)"
    permission = apply_linked(None, cases[1][0])
    assert permission is not None
    assert (permission.tool_name, permission.detail) == ("bash", "rm -rf build")
    question = apply_linked(None, cases[2][0])
    assert question is not None
    assert question.questions == asked
    assert apply_linked(state, None) is None  # the link went down: withdrawn


def test_an_interrupted_turn_keeps_the_last_reply_and_says_so() -> None:
    before = apply_linked(None, LinkedEvent(K.TURN_ENDED, last_message="First."))
    after = apply_linked(before, LinkedEvent(K.TURN_ENDED, interrupted=True, last_message="half"))
    assert after is not None
    assert (after.state, after.interrupted, after.last_message) == (AgentState.IDLE, True, "First.")
    assert HookState.load(after.dump()).interrupted


# --- a live link is authoritative --------------------------------------------------------------------------------


def _screen(state: AgentState, since: float = 0.0, rule: str = "r", **kw: Any) -> ScreenState:
    return ScreenState(Classification(state=state, rule=rule, **kw), "text", since)


def test_a_live_link_beats_a_screen_dialog_and_a_stale_busy() -> None:
    busy = HookState(AgentState.BUSY, at=0.0)
    dialog = _screen(AgentState.NEEDS_PERMISSION, since=50.0, tool_name="bash")
    assert merge(busy, dialog, 100.0).state == AgentState.NEEDS_PERMISSION  # unlinked: the screen's dialog wins
    linked = merge(busy, dialog, 100.0, linked=True)
    assert (linked.state, linked.source, linked.pending) == (AgentState.BUSY, StateSource.REMOTE, None)
    idle_box = _screen(AgentState.IDLE, rule=None)  # nothing at work on screen
    assert merge(busy, idle_box, 1000.0, busy_stale=5).source == StateSource.STALE_HOOK  # unlinked: dropped
    assert merge(busy, idle_box, 1000.0, busy_stale=5, linked=True).state == AgentState.BUSY  # linked: not


def test_a_live_link_s_request_is_the_pending_one() -> None:
    asked = HookState(AgentState.NEEDS_PERMISSION, at=0.0, tool_name="bash", detail="ls")
    found = merge(asked, _screen(AgentState.BUSY, since=99.0), 100.0, linked=True)
    assert (found.state, found.source) == (AgentState.NEEDS_PERMISSION, StateSource.REMOTE)
    assert found.pending is not None
    assert (found.pending.tool_name, found.pending.detail) == ("bash", "ls")


def test_linked_without_a_word_yet_is_unknown_and_down_is_the_screen_s() -> None:
    assert merge(None, _screen(AgentState.IDLE), 1.0, linked=True).state == AgentState.UNKNOWN
    assert merge(None, _screen(AgentState.IDLE), 1.0).state == AgentState.IDLE


def test_an_interrupted_turn_is_no_finished_turn() -> None:
    stopped = HookState(AgentState.IDLE, at=0.0, interrupted=True)
    assert merge(stopped, None, 1.0, linked=True).source == StateSource.STALE_HOOK
    watcher = TurnWatcher()

    def seen(state: AgentState, source: StateSource, at: float) -> list[str]:
        session = type("S", (), {"id": "s", "state": state, "state_source": source, "needs_attention": False,
                                 "unanswered": False})()  # fmt: skip
        return watcher.observe([session], at)  # type: ignore[list-item]

    seen(AgentState.BUSY, StateSource.REMOTE, 0.0)
    seen(AgentState.BUSY, StateSource.REMOTE, MIN_BUSY_SECONDS + 1)
    assert seen(AgentState.IDLE, StateSource.STALE_HOOK, 20.0) == []
    assert seen(AgentState.IDLE, StateSource.STALE_HOOK, 20.0 + SETTLE_SECONDS + 1) == []


# --- the OpenCode tracker ----------------------------------------------------------------------------------------


def ev(kind: str, **properties: Any) -> Event:
    return Event(kind, properties)


def created(sid: str, parent: str | None = None) -> Event:
    return ev("session.created", info={"id": sid, **({"parentID": parent} if parent else {})})


def status(sid: str, kind: str, **more: Any) -> Event:
    return ev("session.status", sessionID=sid, status={"type": kind, **more})


def permission(request: str, sid: str) -> Event:
    return ev("permission.asked", id=request, sessionID=sid, permission="bash", patterns=["rm -rf build"])


def kinds(events: list[LinkedEvent]) -> list[LinkedKind]:
    return [e.kind for e in events]


def test_the_current_session_is_the_latest_active_root() -> None:
    t = OpenCodeTracker()
    assert t.event(created("ses_a")) == []  # a new, idle session: nothing to say
    assert t.current == "ses_a"
    assert kinds(t.event(status("ses_a", "busy"))) == [K.TURN_STARTED]
    t.event(created("ses_b"))
    assert t.current == "ses_b"  # the TUI opened a new one
    assert t.event(status("ses_a", "idle")) == []  # not the one shown: says nothing now
    assert kinds(t.event(ev("message.updated", info={"role": "user", "sessionID": "ses_a"}))) == []  # idle a
    assert t.current == "ses_a"
    t.event(status("ses_b", "busy"))
    assert t.current == "ses_b"
    retry = t.event(status("ses_b", "retry", attempt=2))
    assert [(e.kind, e.detail) for e in retry] == [(K.TURN_STARTED, "retrying (attempt 2)")]


def test_a_switch_says_the_new_session_s_state() -> None:
    t = OpenCodeTracker()
    t.event(created("ses_a"))
    t.event(created("ses_b"))
    t.event(permission("per_1", "ses_a"))  # asked in a session not shown
    switched = t.event(ev("message.updated", info={"role": "user", "sessionID": "ses_a"}))
    assert [(e.kind, e.request_id) for e in switched] == [(K.PERMISSION_ASKED, "per_1")]


def test_a_subagent_s_requests_are_the_pane_s() -> None:
    t = OpenCodeTracker()
    t.event(created("ses_root"))
    t.event(status("ses_root", "busy"))
    t.event(created("ses_child", parent="ses_root"))
    assert t.current == "ses_root"  # a child is no new current session
    t.event(status("ses_child", "busy"))
    asked = t.event(permission("per_1", "ses_child"))
    assert [(e.kind, e.request_id, e.tool_name, e.detail) for e in asked] == [
        (K.PERMISSION_ASKED, "per_1", "bash", "rm -rf build")
    ]
    assert kinds(t.event(ev("permission.replied", sessionID="ses_child", requestID="per_1", reply="once"))) == [
        K.ANSWERED
    ]
    assert t.event(status("ses_child", "idle")) == []  # the subagent ended; its parent works on
    t.event(ev("message.updated", info={"id": "msg_1", "role": "assistant", "sessionID": "ses_root"}))
    t.event(ev("message.part.updated", part={"type": "text", "sessionID": "ses_root", "text": "Typed.",
                                             "messageID": "msg_0"}))  # the owner's own words: no reply  # fmt: skip
    t.event(ev("message.part.updated", part={"type": "text", "sessionID": "ses_root", "text": "All done.",
                                             "messageID": "msg_1"}))  # fmt: skip
    ended = t.event(ev("session.idle", sessionID="ses_root"))
    assert [(e.kind, e.last_message) for e in ended] == [(K.TURN_ENDED, "All done.")]


def test_two_requests_show_one_at_a_time() -> None:
    t = OpenCodeTracker()
    t.event(created("ses_a"))
    t.event(status("ses_a", "busy"))
    assert kinds(t.event(permission("per_1", "ses_a"))) == [K.PERMISSION_ASKED]
    question = ev("question.asked", id="que_2", sessionID="ses_a", questions=[
        {"question": "Which?", "header": "Pick", "multiple": True, "options": [{"label": "A", "description": "a"}]}
    ])  # fmt: skip
    assert t.event(question) == []  # the first is still shown
    after = t.event(ev("permission.replied", sessionID="ses_a", requestID="per_1", reply="once"))
    assert [(e.kind, e.request_id) for e in after] == [(K.QUESTION_ASKED, "que_2")]
    assert after[0].questions == [
        PendingQuestion(
            question="Which?",
            header="Pick",
            multi_select=True,
            free_text=True,
            options=[QuestionOption(label="A", description="a")],
        )
    ]
    assert kinds(t.event(ev("question.rejected", sessionID="ses_a", requestID="que_2"))) == [K.ANSWERED]


def test_aborted_and_failed_turns() -> None:
    t = OpenCodeTracker()
    t.event(created("ses_a"))
    t.event(status("ses_a", "busy"))
    stopped = t.event(ev("session.error", sessionID="ses_a", error={"name": "MessageAbortedError", "data": {}}))
    assert [(e.kind, e.interrupted) for e in stopped] == [(K.TURN_ENDED, True)]
    assert t.event(status("ses_a", "idle")) == []  # no second turn end after the abort
    t.event(status("ses_a", "busy"))
    error = {"name": "APIError", "data": {"message": "rate limited"}}
    failed = t.event(ev("session.error", sessionID="ses_a", error=error))
    assert [(e.kind, e.error) for e in failed] == [(K.ERROR, "APIError: rate limited")]


def test_a_request_is_pushed_once() -> None:
    t = OpenCodeTracker()
    asked = LinkedEvent(K.PERMISSION_ASKED, request_id="per_1")
    assert t.pushes(asked)
    assert not t.pushes(asked)  # found again (a resync, a switch back): no second push
    assert t.pushes(LinkedEvent(K.TURN_ENDED))  # what has no request is not deduped here
    t.event(ev("permission.replied", sessionID="ses_a", requestID="per_1", reply="once"))
    assert t.pushes(asked)  # answered and asked again: news again


def test_disposal_resyncs_and_unknown_events_are_quiet() -> None:
    t = OpenCodeTracker()
    with pytest.raises(Resync):
        t.event(ev("server.instance.disposed"))
    for kind in ("server.heartbeat", "message.part.delta", "session.compacted", "some.future.event"):
        assert t.event(ev(kind)) == []


class FakeServer:
    """What `/session`, `/session/status`, `/permission`, `/question` and `/session/{id}` answer."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.asked: list[str] = []

    def request(self, method: str, path: str, body: object = None, timeout: float = 5) -> Any:
        self.asked.append(path)
        if path not in self.answers:
            raise NotFound("not found on the agent's server")
        return self.answers[path]


def _resync_server(**over: Any) -> FakeServer:
    answers = {
        "/session?roots=true&limit=20": [
            {"id": "ses_old", "time": {"updated": 1}},
            {"id": "ses_new", "time": {"updated": 5}},
        ],
        "/session/status": {"ses_child": {"type": "busy"}},
        "/permission": [{"id": "per_1", "sessionID": "ses_child", "permission": "edit", "patterns": ["a.py"]}],
        "/question": [],
        "/session/ses_child": {"id": "ses_child", "parentID": "ses_old"},
    }
    return FakeServer({**answers, **over})


def test_a_pane_takes_only_a_session_its_own_server_spoke_of() -> None:
    """One database for every OpenCode on a project: a session it lists (another pane's, a past run's, newer or
    not) is never the pane's until this server says something of it."""
    t = OpenCodeTracker()
    idle = {"/session/status": {}, "/permission": []}
    t.resync(_resync_server(**idle))
    assert t.current is None
    t.event(Event("message.updated", {"info": {"id": "msg_1", "sessionID": "ses_new", "role": "assistant"}}))
    assert t.current is None  # an assistant's message names no session as shown
    t.event(created("ses_mine"))  # its TUI started one
    assert t.current == "ses_mine"
    t.resync(_resync_server(**idle))  # the link dropped and came back: still its own, the newer one not taken
    assert t.current == "ses_mine"
    restarted = OpenCodeTracker()  # muxtower restarted: its record says which one it was
    restarted.adopt("ses_old")
    restarted.resync(_resync_server(**idle))
    assert restarted.current == "ses_old"


def test_a_resync_finds_the_busy_root_through_its_child_and_its_request() -> None:
    t = OpenCodeTracker()
    t.raised = {"per_1", "per_gone"}
    server = _resync_server()
    found = t.resync(server)
    assert "/session/ses_child" in server.asked  # a subagent: its parent looked up
    assert t.current == "ses_old"  # the one at work, though another is newer
    assert [(e.kind, e.request_id, e.tool_name) for e in found] == [(K.PERMISSION_ASKED, "per_1", "edit")]
    assert t.raised == {"per_1"}  # a request no longer there is forgotten; one still there not pushed again
    assert not t.pushes(found[0])


def test_a_resync_of_an_idle_server() -> None:
    t = OpenCodeTracker()
    found = t.resync(_resync_server(**{"/session/status": {}, "/permission": []}))
    assert t.current is None  # nothing at work here: the listed ones are the project's (any pane's, past runs')
    assert kinds(found) == [K.TURN_ENDED]
    fresh = OpenCodeTracker().resync(FakeServer({"/session?roots=true&limit=20": [], "/session/status": {},
                                                "/permission": [], "/question": []}))  # fmt: skip
    assert kinds(fresh) == [K.TURN_ENDED]  # a TUI with no session yet: idle at its input


# --- the launch side: a password per launch, loopback only ---------------------------------------------------------


@pytest.fixture
def linked_app(make_app: Callable[..., FastAPI], tmp_path: Path) -> FastAPI:
    (tmp_path / "config" / "runtimes").mkdir(parents=True)
    (tmp_path / "config" / "runtimes" / "linked.toml").write_text(RUNTIME)
    return make_app()


def _launched(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> tuple[str, Any]:
    made = app.state.sessions.create(CreateSession(runtime="linked", cwd=str(tmp_path), name="Plan the launch"))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == made.tmux_session)
    return made.id, pane


def test_each_launch_has_a_password_of_its_own_never_in_argv(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path
) -> None:
    handed: list[tuple[str, str]] = []
    linked_app.state.sessions.linker.launched = lambda record, password: handed.append((record.id, password))
    first_id, first = _launched(linked_app, tmux, tmp_path)
    second_id, second = _launched(linked_app, tmux, tmp_path)
    passwords = [first.env["AGENT_PASSWORD"], second.env["AGENT_PASSWORD"]]
    assert len(set(passwords)) == 2 and all(len(p) >= 40 for p in passwords)
    assert handed == [(first_id, passwords[0]), (second_id, passwords[1])]
    for pane in (first, second):
        assert pane.argv[1:5] == ["--port", "0", "--hostname", "127.0.0.1"]
        argv = " ".join([*pane.argv, *pane.command, *(f"{k}={v}" for k, v in pane.tmux_env.items())])
        assert pane.env["AGENT_PASSWORD"] not in argv


def test_a_relaunch_of_the_same_session_has_a_new_password(linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    sessions = linked_app.state.sessions
    sessions.linker.launched = lambda record, password: None
    session_id, pane = _launched(linked_app, tmux, tmp_path)
    record = sessions.repo.get(session_id)
    runtime = sessions.runtime_of(record)
    sessions.interrupt(record)
    record = sessions.repo.get(session_id)
    sessions.launch(runtime, record.cwd, [], None, True, again=record)
    again = [p for p in tmux.panes.values() if p.tmux_env.get("MUXTOWER_SESSION_ID") == session_id][-1]
    assert again is not pane
    assert again.env["AGENT_PASSWORD"] != pane.env["AGENT_PASSWORD"]


@pytest.mark.parametrize(
    "args",
    [
        '["--port", "0"]',  # no host: OpenCode's default is not ours to trust
        '["--port", "0", "--hostname", "0.0.0.0"]',
        '["--port", "0", "--hostname", "127.0.0.1", "--hostname", "::1"]',
        '["--port", "0", "--hostname=localhost"]',
    ],
)
def test_a_server_not_pinned_to_ipv4_loopback_is_dropped(
    tmp_path: Path, args: str, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "linked.toml").write_text(RUNTIME.replace(ARGS, args))
    assert load_runtimes(tmp_path)["linked"].config.server is None
    assert "its args must give --hostname 127.0.0.1" in caplog.text


def test_the_equals_form_pins_too(tmp_path: Path) -> None:
    (tmp_path / "linked.toml").write_text(RUNTIME.replace(ARGS, '["--hostname=127.0.0.1"]'))
    assert load_runtimes(tmp_path)["linked"].config.server is not None


def test_only_an_ipv4_loopback_listener_is_found(tmp_path: Path) -> None:
    """The pane's own process listens on ::1 (tcp6) and 0.0.0.0: neither is its server."""
    proc = _proc(tmp_path, {101: [11, 12]}, [("00000000", 4096, "0A", 12)])
    (proc / "net" / "tcp6").write_text(
        "  sl  local_address remote_address st\n"
        "   0: 00000000000000000000000001000000:1000 "
        "00000000000000000000000000000000:0000 0A 0:0 00:0 0 1000 0 11 1 0\n"
    )
    from muxtower.infra import listeners

    assert listeners.wait_for_listener(100, proc=proc, timeout=0) is None
    ipv4 = _proc(tmp_path / "v4", {101: [13]}, [(LOOP, 4096, "0A", 13)])
    assert listeners.wait_for_listener(100, proc=ipv4, timeout=0) == 4096


# --- the linker ------------------------------------------------------------------------------------------------


def _linker(app: FastAPI, tmux: FakeTmux, tmp_path: Path, published: list[str]) -> tuple[Linker, str]:
    sessions = app.state.sessions
    sessions.linker.launched = lambda record, password: None
    session_id, pane = _launched(app, tmux, tmp_path)
    pane.info = replace(pane.info, pid=100)
    proc = _proc(tmp_path / "proc-root", {101: [11]}, [(LOOP, 4096, "0A", 11)])
    linker = Linker(sessions, tmux, published.append, proc=proc, threads=False)
    sessions.linker = linker
    return linker, session_id


def test_the_linker_records_the_pane_s_port_and_links_it(linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    published: list[str] = []
    linker, session_id = _linker(linked_app, tmux, tmp_path, published)
    sessions = linked_app.state.sessions
    linker.launched(sessions.repo.get(session_id), "pw-launch")
    found = sessions.link_files.load(session_id)
    assert found is not None
    assert (found.port, found.password) == (4096, "pw-launch")
    linked = linker._links[session_id]
    assert linked.link.port == 4096
    assert linked.link.owner(4096) and not linked.link.owner(5000)


def test_what_a_link_says_is_the_session_s_and_pushed_once(linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    published: list[str] = []
    linker, session_id = _linker(linked_app, tmux, tmp_path, published)
    sessions = linked_app.state.sessions
    linker._start(sessions.repo.get(session_id), 4096, "pw")
    linked = linker._links[session_id]
    link, tracker = linked.link, linked.tracker
    for event in (created("ses_a"), status("ses_a", "busy"), permission("per_1", "ses_a")):
        link.on_event(event)
    view = sessions.get(session_id)
    assert (view.state, view.state_source) == (AgentState.NEEDS_PERMISSION, StateSource.REMOTE)
    assert published.count(f"attention:{session_id}") == 1
    assert linker.current(session_id) == "ses_a"
    link.on_state(LinkState.DOWN)  # dropped: withdrawn, the screen's again
    assert sessions.get(session_id).state_source != StateSource.REMOTE
    link.resync(_resync_server(**{
        "/session?roots=true&limit=20": [{"id": "ses_a", "time": {"updated": 1}}],
        "/session/status": {"ses_a": {"type": "busy"}},
        "/permission": [{"id": "per_1", "sessionID": "ses_a", "permission": "bash", "patterns": []}],
    }))  # fmt: skip
    assert sessions.get(session_id).state == AgentState.NEEDS_PERMISSION
    assert published.count(f"attention:{session_id}") == 1  # the same request: not pushed again
    assert tracker.current == "ses_a"


def test_a_pane_that_never_listens_is_not_linked(
    linked_app: FastAPI,
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    published: list[str] = []
    linker, session_id = _linker(linked_app, tmux, tmp_path, published)
    linker.proc = _proc(tmp_path / "silent", {}, [])
    monkeypatch.setattr("muxtower.sessions.linking.wait_for_listener", lambda pid, refused, proc: None)
    linker.launched(linked_app.state.sessions.repo.get(session_id), "pw")
    assert session_id not in linker._links
    assert linked_app.state.sessions.link_files.load(session_id) is None
    assert f"session {session_id}: linked did not listen; this session is not linked" in caplog.text


def test_after_a_restart_live_panes_link_again_and_ended_ones_close(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path
) -> None:
    published: list[str] = []
    linker, session_id = _linker(linked_app, tmux, tmp_path, published)
    sessions = linked_app.state.sessions
    assert linker.relink() == 0  # no link file yet
    sessions.link_files.save(session_id, 4096, "pw")
    assert linker.relink() == 1
    assert linker.relink() == 0  # already linked
    closed: list[bool] = []
    linker._links[session_id].link.close = lambda: closed.append(True)  # type: ignore[method-assign]
    sessions.forget(session_id)
    assert closed == [True]
    assert session_id not in linker._links
    assert sessions.link_files.load(session_id) is None


def test_the_daemon_s_own_port_is_refused(linked_app: FastAPI) -> None:
    linker = linked_app.state.sessions.linker
    assert linker.refused == {int(linked_app.state.sessions.config.local_url.rsplit(":", 1)[1].split("/")[0])}


def test_a_hook_state_from_before_the_link_is_not_carried_into_it(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path
) -> None:
    published: list[str] = []
    _, session_id = _linker(linked_app, tmux, tmp_path, published)
    sessions = linked_app.state.sessions
    live = sessions.live_of(session_id)
    live.hook = HookState(AgentState.IDLE, at=0.0, last_message="old")
    sessions.apply_linked(session_id, LinkedEvent(K.TURN_STARTED))
    assert live.linked and live.hook is not None and live.hook.last_message is None
    saved = json.loads(sessions.repo.load_hook_state(session_id))
    assert saved["state"] == "busy"
    assert sessions.apply_linked("no-such-session", LinkedEvent(K.TURN_STARTED)) is None


def test_a_runtime_with_hooks_cannot_also_link(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A hook and a link would both write `LiveSession.hook`: the link goes, the hooks stay."""
    (tmp_path / "linked.toml").write_text(RUNTIME.replace('binary = "agent"\n', 'binary = "agent"\nhooks = "codex"\n'))
    config = load_runtimes(tmp_path)["linked"].config
    assert config.server is None
    assert config.hooks == "codex"
    assert "ignoring [server] in runtime file linked.toml: a runtime with hooks cannot also link" in caplog.text


def test_writers_of_a_session_s_state_lose_no_update(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two threads (a hook's request, a link's thread) change `live.hook` at once: each sees the other's."""
    published: list[str] = []
    _, session_id = _linker(linked_app, tmux, tmp_path, published)
    sessions = linked_app.state.sessions
    sessions.live.pop(session_id, None)  # both threads also race to make it

    def counted(previous: HookState | None, event: LinkedEvent | None) -> HookState:
        seen = int(previous.detail or 0) if previous else 0
        time.sleep(0.001)  # read, then a gap another writer would fall into
        return HookState(AgentState.BUSY, at=0.0, detail=str(seen + 1))

    monkeypatch.setattr("muxtower.sessions.service.apply_linked", counted)
    sessions.apply_linked(session_id, LinkedEvent(K.TURN_STARTED))  # linked from here on: each carries on

    def write() -> None:
        for _ in range(40):
            sessions.apply_linked(session_id, LinkedEvent(K.TURN_STARTED))

    threads = [threading.Thread(target=write) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sessions.live_of(session_id).hook.detail == "81"
