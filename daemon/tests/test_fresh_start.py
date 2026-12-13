"""Fresh start (`sessions/fresh_start.py`): the handover worded (role and team lines left out where they do not
apply), each refusal, the clear typed and only a new conversation's SessionStart after it taking effect (never a
compaction's or a resume's, never twice), the handover sent once when idle, the bounded waits, a restart mid-way
settled both ways, nothing else typed meanwhile, and a node's session started fresh on its node (an older node's
not offered)."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.nodes.api import NodeApi
from muxtower.nodes.protocol import PROTOCOL, supports
from muxtower.playbook.service import PutPlaybook
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.fresh_start import DEFAULT_MESSAGE, FreshStarts, finish, with_role, without_playbook
from muxtower.sessions.models import FreshStartPhase
from muxtower.teams.ports import Task
from tests import screens
from tests.fakes import FakeTmux
from tests.test_interrupt import _link

CLEAR = ("text", "/clear")


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock() -> Clock:
    return Clock()


def _launch(app: FastAPI, tmux: FakeTmux, tmp_path: Path, clock: Clock) -> tuple[str, Any, dict[str, str]]:
    """A Claude Code session muxtower started (hooks on), idle at its empty box, its conversation `conv-a`."""
    client, auth = TestClient(app), _auth(app)
    res = client.post("/v1/sessions", json={"runtime": "claude", "cwd": str(tmp_path)}, headers=auth)
    assert res.status_code == 201, res.text
    sid = res.json()["id"]
    pane = next(p for p in tmux.panes.values() if p.env.get("MUXTOWER_SESSION_ID") == sid)
    pane.screen = screens.IDLE_BOX
    sessions = app.state.sessions
    record = sessions.repo.get(sid)
    record.agent_id = "conv-a"
    sessions.repo.upsert(record)
    starts: FreshStarts = sessions.fresh_starts
    starts.clock = clock
    hook_headers = {"Authorization": f"Bearer {pane.env['MUXTOWER_HOOK_TOKEN']}", "X-Muxtower-Session": sid}
    _hook(app, hook_headers, hook_event_name="Stop")
    app.state.monitor.tick()
    pane.sent.clear()
    return sid, pane, hook_headers


def _auth(app: FastAPI) -> dict[str, str]:
    """The phone's token, made once per app."""
    if not hasattr(app.state, "phone_auth"):
        _, token = app.state.tokens.create("phone")
        app.state.phone_auth = {"Authorization": f"Bearer {token}"}
    return dict(app.state.phone_auth)


def _hook(app: FastAPI, headers: dict[str, str], **body: Any) -> None:
    answer = TestClient(app).post("/v1/hooks/claude-code", json=body, headers=headers)
    assert answer.status_code < 300, answer.text


def _texts(pane: Any) -> list[str]:
    return [text for kind, text in pane.sent if kind in ("text", "paste")]


# --- the words -----------------------------------------------------------------------------------------------------


def test_the_handover_leaves_out_the_role_line_without_a_role_and_the_team_line_without_its_tools() -> None:
    with_one = with_role(DEFAULT_MESSAGE, "API developer")
    said = finish(with_one, "/srv/acme/conv-a.jsonl", team_tools=True)
    assert said == (
        "Your conversation was cleared to save cost. Your role: API developer. Call read_playbook and follow your "
        "team's playbook before carrying on. Your previous conversation is in /srv/acme/conv-a.jsonl (search it, "
        "don't read it whole), if you need detail."
    )
    bare = finish(with_role(DEFAULT_MESSAGE, None), None, team_tools=False)
    assert bare == "Your conversation was cleared to save cost."  # no role, no tools, no earlier file: one line left
    assert "\n" not in said  # one line: a newline could send it early
    assert "read_playbook" not in finish(without_playbook(with_one), None, team_tools=True)  # the project has none


# --- the action ----------------------------------------------------------------------------------------------------


def test_a_fresh_start_types_the_clear_then_the_handover_once_its_new_conversation_started(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    app = make_app()
    sid, pane, hooks = _launch(app, tmux, tmp_path, clock)
    client, auth = TestClient(app), _auth(app)
    assert app.state.directory.get(sid).capabilities.fresh_start
    preview = client.get(f"/v1/sessions/{sid}/fresh-start", headers=auth)
    assert preview.status_code == 200 and "read_playbook" not in preview.json()["message"]  # no playbook here
    app.state.playbook.put("shared", PutPlaybook(text="- Report once, then go on.", base_version=0), "phone")
    preview = client.get(f"/v1/sessions/{sid}/fresh-start", headers=auth)
    assert "Call read_playbook" in preview.json()["message"]
    assert "Your role" not in preview.json()["message"] and pane.sent == []  # no role yet; a preview types nothing
    started = client.post(f"/v1/sessions/{sid}/fresh-start", headers=auth)
    assert started.status_code == 202 and started.json()["message"] == preview.json()["message"]
    assert _texts(pane) == ["/clear"]
    assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["fresh_start"] == "clearing"
    starts = app.state.sessions.fresh_starts
    clock.advance(1)
    for source in ("compact", "resume"):  # the same conversation goes on: never the clear
        _hook(app, hooks, hook_event_name="SessionStart", source=source, session_id="conv-b")
    _hook(app, hooks, hook_event_name="SessionStart", source="clear", session_id="conv-a")  # not a new one
    assert starts.phase(sid) == FreshStartPhase.CLEARING
    _hook(app, hooks, hook_event_name="SessionStart", source="clear", session_id="conv-b")
    _hook(app, hooks, hook_event_name="SessionStart", source="clear", session_id="conv-b")  # repeated: once
    assert starts.phase(sid) == FreshStartPhase.HANDING_OVER
    starts.tick()
    starts.tick()
    assert _texts(pane) == ["/clear", preview.json()["message"]]  # the handover, once
    assert starts.phase(sid) is None and starts.repo.list() == []
    assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["fresh_start"] is None


def test_while_it_starts_fresh_nothing_else_is_typed_but_a_choice_is_still_answered(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    app = make_app()
    sid, pane, _ = _launch(app, tmux, tmp_path, clock)
    client, auth = TestClient(app), _auth(app)
    assert client.post(f"/v1/sessions/{sid}/fresh-start", headers=auth).status_code == 202
    typed = client.post(f"/v1/sessions/{sid}/input", json={"text": "hello", "enter": True}, headers=auth)
    assert typed.status_code == 409 and "fresh start" in typed.json()["detail"]
    answered = client.post(f"/v1/sessions/{sid}/approve", json={"answers": [["Postgres"]]}, headers=auth)
    assert answered.status_code == 409  # answers may be words typed in
    again = client.post(f"/v1/sessions/{sid}/fresh-start", headers=auth)
    assert again.status_code == 409  # one under way
    with pytest.raises(Exception, match="fresh start"):
        app.state.directory.approve(sid, None, [["x"]])
    assert _texts(pane) == ["/clear"]


def test_a_task_waits_for_the_handover(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    app = make_app()
    sid, pane, _ = _launch(app, tmux, tmp_path, clock)
    assert TestClient(app).post(f"/v1/sessions/{sid}/fresh-start", headers=_auth(app)).status_code == 202
    tasks = app.state.team_tasks
    task = tasks.repo.add(Task(0, clock.now, None, "phone", sid, "Plan the launch", "held"))
    tasks.deliver()
    [held] = [t for t in tasks.repo.held() if t.id == task.id]
    assert held.held_reason == "fresh_start" and _texts(pane) == ["/clear"]


@pytest.mark.parametrize(
    ("setup", "why"),
    [
        ("busy", "at work"),
        ("prompt", "prompt"),
        ("box", "input box"),
        ("interrupted", "interrupted"),
        ("resuming", "starting again"),
        ("no_agent", "nothing to clear yet"),
    ],
)
def test_it_is_refused_when_it_cannot_start_fresh_now(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, clock: Clock, setup: str, why: str
) -> None:
    app = make_app()
    sid, pane, hooks = _launch(app, tmux, tmp_path, clock)
    starts = app.state.sessions.fresh_starts
    if setup == "busy":
        _hook(app, hooks, hook_event_name="UserPromptSubmit")
    elif setup == "prompt":
        _hook(app, hooks, hook_event_name="PermissionRequest", tool_name="Bash", tool_input={"command": "make"})
    elif setup == "box":
        starts.box_taken = lambda _sid: True
    elif setup == "interrupted":
        record = app.state.sessions.repo.get(sid)
        record.interrupted_at = clock.now
        app.state.sessions.repo.upsert(record)
    elif setup == "resuming":
        starts.resuming = lambda: [sid]
    elif setup == "no_agent":  # no conversation known yet: nothing to clear, no baseline to tell a new one by
        record = app.state.sessions.repo.get(sid)
        record.agent_id = None
        app.state.sessions.repo.upsert(record)
    client, auth = TestClient(app), _auth(app)
    for answer in (client.get(f"/v1/sessions/{sid}/fresh-start", headers=auth),
                   client.post(f"/v1/sessions/{sid}/fresh-start", headers=auth)):  # fmt: skip
        assert answer.status_code == 409 and why in answer.json()["detail"], answer.text
    assert _texts(pane) == [] and starts.repo.list() == []


def test_an_adopted_pane_without_hooks_is_not_offered_it(make_app: Callable[..., FastAPI], tmux: FakeTmux) -> None:
    app = make_app()
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.IDLE_BOX
    app.state.monitor.tick()
    [listed] = app.state.directory.list()
    assert not listed.capabilities.fresh_start  # nothing would tell it took effect
    answer = TestClient(app).post(f"/v1/sessions/{listed.id}/fresh-start", headers=_auth(app))
    assert answer.status_code == 409 and pane.sent == []


# --- bounded waits and a restart -----------------------------------------------------------------------------------


def _failures(app: FastAPI) -> list[tuple[str, Any]]:
    seen: list[tuple[str, Any]] = []
    starts = app.state.sessions.fresh_starts
    publish = starts.publish

    def both(topic: str, payload: Any) -> None:
        seen.append((topic, payload))
        publish(topic, payload)

    starts.publish = both
    return seen


def test_no_new_conversation_in_time_drops_it_and_says_so(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    app = make_app()
    sid, pane, _ = _launch(app, tmux, tmp_path, clock)
    seen = _failures(app)
    assert TestClient(app).post(f"/v1/sessions/{sid}/fresh-start", headers=_auth(app)).status_code == 202
    starts = app.state.sessions.fresh_starts
    clock.advance(29)
    starts.tick()
    assert starts.phase(sid) == FreshStartPhase.CLEARING  # within its 30 s
    clock.advance(2)
    starts.tick()
    assert starts.phase(sid) is None and _texts(pane) == ["/clear"]
    assert [t for t, _ in seen if t.startswith("fresh_start_failed:")] == [f"fresh_start_failed:{sid}"]


def test_never_ready_for_its_handover_drops_it_after_the_bound(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    app = make_app()
    sid, pane, hooks = _launch(app, tmux, tmp_path, clock)
    seen = _failures(app)
    assert TestClient(app).post(f"/v1/sessions/{sid}/fresh-start", headers=_auth(app)).status_code == 202
    clock.advance(1)
    _hook(app, hooks, hook_event_name="SessionStart", source="clear", session_id="conv-b")
    _hook(app, hooks, hook_event_name="UserPromptSubmit")  # at work (someone typed in its terminal)
    starts = app.state.sessions.fresh_starts
    clock.advance(119)
    starts.tick()
    assert starts.phase(sid) == FreshStartPhase.HANDING_OVER and _texts(pane) == ["/clear"]
    clock.advance(2)
    starts.tick()
    assert starts.phase(sid) is None and _texts(pane) == ["/clear"]  # no handover into a turn
    assert any(t == f"fresh_start_failed:{sid}" and "cleared" in p for t, p in seen)


def test_a_restart_after_its_new_conversation_sends_the_handover(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    app = make_app()
    sid, pane, _ = _launch(app, tmux, tmp_path, clock)
    assert TestClient(app).post(f"/v1/sessions/{sid}/fresh-start", headers=_auth(app)).status_code == 202
    record = app.state.sessions.repo.get(sid)
    record.agent_id = "conv-b"  # its new conversation, seen while the daemon was down (its hook lost)
    app.state.sessions.repo.upsert(record)
    again = FreshStarts(app.state.sessions.fresh_starts.repo, app.state.sessions, lambda *_: None, clock)
    again.send = app.state.sessions.fresh_starts.send
    clock.advance(600)  # long past both bounds: the wait counts from the restart
    again.settle()
    assert again.phase(sid) is None and _texts(pane)[-1].startswith("Your conversation was cleared")
    assert len(_texts(pane)) == 2


def test_a_restart_that_cannot_tell_drops_it_and_says_it_may_have_cleared(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    app = make_app()
    sid, pane, _ = _launch(app, tmux, tmp_path, clock)
    assert TestClient(app).post(f"/v1/sessions/{sid}/fresh-start", headers=_auth(app)).status_code == 202
    told: list[tuple[str, Any]] = []
    within = FreshStarts(app.state.sessions.fresh_starts.repo, app.state.sessions, lambda *a: told.append(a), clock)
    clock.advance(10)
    within.settle()
    assert within.phase(sid) == FreshStartPhase.CLEARING  # within 30 s: its hook may still come
    later = FreshStarts(app.state.sessions.fresh_starts.repo, app.state.sessions, lambda *a: told.append(a), clock)
    clock.advance(60)
    later.settle()
    assert later.phase(sid) is None and later.repo.list() == [] and _texts(pane) == ["/clear"]
    assert (f"fresh_start_failed:{sid}", "it did not show a new conversation in time: it may have been cleared; "
                                         "nothing was sent") in told  # fmt: skip


def test_a_session_gone_mid_way_drops_it(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    app = make_app()
    sid, _, _ = _launch(app, tmux, tmp_path, clock)
    seen = _failures(app)
    assert TestClient(app).post(f"/v1/sessions/{sid}/fresh-start", headers=_auth(app)).status_code == 202
    app.state.sessions.repo.delete(sid)
    app.state.sessions.fresh_starts.tick()
    assert app.state.sessions.fresh_starts.repo.list() == []
    assert any(t == f"fresh_start_failed:{sid}" for t, _ in seen)


# --- a node's session ----------------------------------------------------------------------------------------------


def _node_session(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, clock: Clock) -> Any:
    node = make_app(state_dir=tmp_path / "node")
    sid, pane, hooks = _launch(node, tmux, tmp_path, clock)
    api = NodeApi(node.state.directory, None, None, None, node.state.audit, None)  # type: ignore[arg-type]
    hub = make_app(state_dir=tmp_path / "hub")
    name, _ = hub.state.nodes.claim("build-box")
    return node, sid, pane, hooks, api, hub, name


def test_a_nodes_session_starts_fresh_on_its_node_with_the_hubs_words(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    node, sid, pane, hooks, api, hub, name = _node_session(make_app, tmux, tmp_path, clock)
    asked: list[str] = []

    async def run() -> None:
        _link(hub, api, name, asked, PROTOCOL)
        [listed] = hub.state.directory.list()
        assert listed.capabilities.fresh_start
        client, auth = TestClient(hub), _auth(hub)
        answer: Any = await asyncio.to_thread(client.post, f"/v1/sessions/{listed.id}/fresh-start", headers=auth)
        assert answer.status_code == 202 and asked == ["fresh_start"]
        assert _texts(pane) == ["/clear"] and node.state.sessions.fresh_starts.phase(sid) == FreshStartPhase.CLEARING

    asyncio.run(run())


def test_an_older_node_is_not_offered_it_nor_asked(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    _, _, pane, _, api, hub, name = _node_session(make_app, tmux, tmp_path, clock)
    asked: list[str] = []

    async def run() -> None:
        _link(hub, api, name, asked, 7)
        [listed] = hub.state.directory.list()
        assert not listed.capabilities.fresh_start
        client, auth = TestClient(hub), _auth(hub)
        answer: Any = await asyncio.to_thread(client.post, f"/v1/sessions/{listed.id}/fresh-start", headers=auth)
        assert answer.status_code == 409 and asked == [] and pane.sent == []

    asyncio.run(run())


def test_the_method_raises_the_protocol() -> None:
    assert PROTOCOL >= 8 and supports(8, "fresh_start") and not supports(7, "fresh_start")


def test_a_new_conversation_of_a_pane_keeps_the_one_it_replaced_on_record(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    app = make_app()
    sid, _, _ = _launch(app, tmux, tmp_path, clock)
    sessions = app.state.sessions
    new = "0b1c2d3e-4f50-4617-8293-a4b5c6d7e8f9"
    sessions.know_agent(sessions.repo.get(sid), str(tmp_path / f"{new}.jsonl"))  # a /clear, typed by hand or not
    assert sessions.repo.get(sid).agent_id == new
    assert sorted(sessions.repo.agent_ids_of(sid)) == sorted(["conv-a", new])


def test_codex_is_not_offered_it_until_its_new_conversation_source_is_confirmed() -> None:
    shipped = load_runtimes(None)
    assert shipped["claude-code"].config.clear_command == "/clear"
    assert shipped["claude-code"].config.cleared_sources == ["clear"]
    assert shipped["codex"].config.clear_command is None  # off until a real pane confirms what /new sends
