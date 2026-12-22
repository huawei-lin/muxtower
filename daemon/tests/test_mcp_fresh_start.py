"""Teammates use the same fresh start as the app, including on a node."""

import asyncio
from pathlib import Path
from typing import Any

import pytest

from muxtower.errors import Conflict, Invalid, Unavailable
from muxtower.mcp.caller import CALLER, Caller
from muxtower.mcp.fresh_start import FreshArgs
from muxtower.nodes.protocol import PROTOCOL
from tests.test_fresh_start import Clock, _failures, _hook, _launch, _node_session, _texts
from tests.test_interrupt import _link


def _call(app: Any, me: str, sid: str, **kw: Any) -> str:
    token = CALLER.set(Caller("worker", me))
    try:
        return app.state.mcp.tools["fresh_start"].run(FreshArgs(session_id=sid, **kw))
    finally:
        CALLER.reset(token)


@pytest.fixture
def team(make_app: Any, tmux: Any, tmp_path: Path) -> Any:
    app, clock = make_app(), Clock()
    me, _, _ = _launch(app, tmux, tmp_path, clock)
    sid, pane, hooks = _launch(app, tmux, tmp_path, clock)
    for member in (me, sid):
        app.state.teams.set_project(member, "acme", False)
    return app, clock, me, sid, pane, hooks


def test_handover(team: Any) -> None:
    app, clock, me, sid, pane, hooks = team
    prompt = "read_playbook {previous}\n" + "x" * 19975
    assert "typed" in _call(app, me, sid, prompt=prompt)
    clock.advance(1)
    _hook(app, hooks, hook_event_name="SessionStart", source="clear", session_id="conv-b")
    app.state.sessions.fresh_starts.tick()
    clear, first = _texts(pane)
    assert clear == "/clear"
    assert first.startswith("Your conversation was cleared")
    assert "[muxtower message from " in first and me in first
    assert first.endswith(prompt.replace("\n", " "))


def test_scope(team: Any) -> None:
    app, _, me, sid, pane, _ = team
    with pytest.raises(Invalid, match="that is you"):
        _call(app, me, me)
    app.state.teams.set_project(sid, "other", False)
    with pytest.raises(Invalid, match="own project"):
        _call(app, me, sid)
    app.state.directory.concierge_id = sid
    with pytest.raises(Invalid, match="concierge"):
        _call(app, me, sid)
    assert not pane.sent


def test_busy_and_force(team: Any, monkeypatch: Any) -> None:
    app, _, me, sid, pane, hooks = team
    _hook(app, hooks, hook_event_name="UserPromptSubmit")
    with pytest.raises(Conflict, match="busy"):
        _call(app, me, sid)
    interrupt = app.state.directory.interrupt

    def stop(target: str) -> None:
        interrupt(target)
        _hook(app, hooks, hook_event_name="Stop")

    monkeypatch.setattr(app.state.directory, "interrupt", stop)
    _call(app, me, sid, force=True)
    assert pane.sent[:2] == [("key", "Escape"), ("text", "/clear")]


def test_permission(team: Any) -> None:
    app, _, me, sid, pane, hooks = team
    _hook(app, hooks, hook_event_name="PermissionRequest", tool_name="Bash", tool_input={"command": "make"})
    with pytest.raises(Conflict, match="needs_permission"):
        _call(app, me, sid, force=True)
    assert not pane.sent


def test_after_a_failed_turn_it_starts_fresh(team: Any) -> None:
    app, _, me, sid, pane, hooks = team
    _hook(app, hooks, hook_event_name="StopFailure", error="rate_limit", last_assistant_message="Slow down.")
    assert app.state.directory.get(sid).state == "error"
    assert _call(app, me, sid).startswith("Clear command typed")
    assert any("/clear" in text for _, text in pane.sent)


def test_unsupported(team: Any, monkeypatch: Any) -> None:
    app, _, me, sid, pane, _ = team
    starts = app.state.sessions.fresh_starts
    monkeypatch.setattr(starts, "offered", lambda record: False)
    with pytest.raises(Conflict, match="Claude Code"):
        _call(app, me, sid)
    assert not pane.sent


def test_failure(team: Any) -> None:
    app, clock, me, sid, _, _ = team
    seen = _failures(app)
    _call(app, me, sid)
    clock.advance(31)
    app.state.sessions.fresh_starts.tick()
    why = next(body for topic, body in seen if topic == f"fresh_start_failed:{sid}")
    app.state.push.notify_fresh_start_failed(sid, why)
    [task] = app.state.team_tasks.repo.held()
    assert task.to_id == me and sid in task.text and why in task.text


def test_node(make_app: Any, tmux: Any, tmp_path: Path) -> None:
    clock = Clock()
    _, _, pane, _, api, hub, name = _node_session(make_app, tmux, tmp_path, clock)
    me, _, _ = _launch(hub, tmux, tmp_path, clock)

    async def run() -> None:
        _link(hub, api, name, [], PROTOCOL)
        sid = next(s.id for s in hub.state.directory.list() if s.node)
        for member in (me, sid):
            await asyncio.to_thread(hub.state.teams.set_project, member, "acme", False)
        record = hub.state.nodes.all()[name].record
        record.version = "0.1.350"
        with pytest.raises(Conflict, match="older muxtower"):
            await asyncio.to_thread(_call, hub, me, sid)
        assert not pane.sent
        record.version = "1"
        await asyncio.to_thread(_call, hub, me, sid)
        assert _texts(pane) == ["/clear"]

    asyncio.run(run())


def test_older_hub(team: Any) -> None:
    app, _, me, sid, pane, _ = team

    def older(*args: Any) -> None:
        raise Invalid("no team tool 'fresh_start' here")

    app.state.mcp.team_tools.forward = older
    with pytest.raises(Unavailable, match="update the hub"):
        _call(app, me, sid)
    assert not pane.sent


def test_force_refuses_a_draft_but_stop_still_works(team: Any, monkeypatch: Any) -> None:
    app, _, me, sid, pane, hooks = team
    _hook(app, hooks, hook_event_name="UserPromptSubmit")
    monkeypatch.setattr(app.state.terminal, "box_taken", lambda sid: True)
    with pytest.raises(Conflict, match="input box"):
        _call(app, me, sid, force=True)
    assert not pane.sent
    app.state.directory.interrupt(sid)
    assert pane.sent == [("key", "Escape")]


def test_force_times_out_without_clearing(team: Any, monkeypatch: Any) -> None:
    app, _, me, sid, pane, hooks = team
    _hook(app, hooks, hook_event_name="UserPromptSubmit")
    monkeypatch.setattr("muxtower.mcp.fresh_start.WAIT_SECONDS", 0)
    with pytest.raises(Conflict, match="in time"):
        _call(app, me, sid, force=True)
    assert pane.sent == [("key", "Escape")]


def test_lost_node_reply_replaces_sender_but_refusal_keeps_it(
    make_app: Any, tmux: Any, tmp_path: Path, monkeypatch: Any
) -> None:
    clock = Clock()
    _, _, _, _, api, hub, name = _node_session(make_app, tmux, tmp_path, clock)
    directory = hub.state.directory
    hub.state.sessions.fresh_starts.clock = clock

    async def run() -> None:
        _link(hub, api, name, [], PROTOCOL)
        [target] = directory.list()
        sid = target.id
        source = directory.source_of(sid)
        directory.fresh_sender(sid, "earlier")

        def lost(*args: Any) -> None:
            raise Unavailable("reply lost")

        def refused(*args: Any) -> None:
            raise Conflict("already under way")

        monkeypatch.setattr(source, "fresh_start", lost)
        with pytest.raises(Unavailable):
            directory.fresh_start(sid, False, sender="worker")
        monkeypatch.setattr(source, "fresh_start", refused)
        with pytest.raises(Conflict):
            directory.fresh_start(sid, False, sender="later")
        hub.state.push.notify_fresh_start_failed(sid, "no signal")
        [task] = hub.state.team_tasks.repo.held()
        assert task.to_id == "worker"

    asyncio.run(run())


def test_old_sender_expires(team: Any) -> None:
    app, clock, me, sid, _, _ = team
    _call(app, me, sid)
    clock.advance(301)
    app.state.push.notify_fresh_start_failed(sid, "no signal")
    assert not app.state.team_tasks.repo.held()


def test_force_never_interrupts_a_fresh_start(team: Any) -> None:
    app, _, me, sid, pane, hooks = team
    _call(app, me, sid)
    _hook(app, hooks, hook_event_name="UserPromptSubmit")
    before = pane.sent.copy()
    with pytest.raises(Conflict, match="under way"):
        _call(app, me, sid, force=True)
    assert pane.sent == before
