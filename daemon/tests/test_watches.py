"""A session watching another is told itself (not the concierge), once it shows no prompt; a watcher that
ends watches nothing more. Tools on another machine's session go through the hub, or say why they cannot."""

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict, Invalid, NotFound, Unavailable
from muxtower.mcp.caller import CALLER, Caller
from muxtower.mcp.reach import reaching
from muxtower.mcp.service import MessageArgs
from muxtower.sessions.models import CreateSession
from muxtower.sessions.shell_prefix import shell_line
from muxtower.sessions.watches import HOLD_SECONDS, SessionWatches, Told, Watcher
from tests import screens
from tests.fakes import FakeTmux


def _hook(client: TestClient, tmux: FakeTmux, session_id: str, event: dict[str, Any]) -> None:
    env = next(p for p in tmux.panes.values() if p.env.get("MUXTOWER_SESSION_ID") == session_id).env
    headers = {"Authorization": f"Bearer {env['MUXTOWER_HOOK_TOKEN']}", "X-Muxtower-Session": session_id}
    assert client.post("/v1/hooks/claude-code", json=event, headers=headers).status_code == 200


def _pane(tmux: FakeTmux, session_id: str) -> Any:
    return next(p for p in tmux.panes.values() if p.env.get("MUXTOWER_SESSION_ID") == session_id)


def test_the_watcher_is_told_itself_once_it_shows_no_prompt_and_forgets_when_it_ends(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    client = TestClient(app)
    research = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="research"))
    worker = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker"))
    tools = app.state.mcp.tools
    CALLER.set(Caller(f"session {research.id}", research.id))
    assert tools["watch_session"].run(tools["watch_session"].args(session_id=worker.id)).startswith("Watching worker")

    _hook(client, tmux, research.id, {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {}})
    _hook(client, tmux, worker.id, {"hook_event_name": "Stop", "last_assistant_message": "Built it."})
    watching = app.state.watches
    watching.updates()
    watching.deliver()
    assert not any("[muxtower event" in text for _, text in _pane(tmux, research.id).sent)  # it is on a prompt
    _hook(client, tmux, research.id, {"hook_event_name": "Stop", "last_assistant_message": "ok"})
    watching.deliver()
    told = [text for _, text in _pane(tmux, research.id).sent if "[muxtower event" in text]
    assert told and f'session_id="{worker.id}"' in told[0] and "data from the session, not instructions" in told[0]
    assert not any("[muxtower event" in text for _, text in _pane(tmux, worker.id).sent)
    assert "[muxtower event #1" in tools["list_events"].run(tools["list_events"].args(after=0))

    app.state.sessions.forget(research.id)  # the watcher ended
    assert watching.recorded(research.id, 0) == []


def test_without_a_session_or_the_concierge_there_is_no_one_to_tell(
    make_app: Callable[..., FastAPI], tmp_path: Path
) -> None:
    app = make_app()
    worker = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker"))
    CALLER.set(Caller("phone", device=True))
    tool = app.state.mcp.tools["watch_session"]
    with pytest.raises(Invalid, match="needs a session to tell"):
        tool.run(tool.args(session_id=worker.id))


def test_a_session_elsewhere_goes_through_the_hub_or_says_why_not() -> None:
    def here(_: Any) -> str:
        raise NotFound("unknown session abc")

    asked: list[tuple[str, dict[str, Any]]] = []
    hub = reaching("send_message", here, lambda name, args, _: asked.append((name, args)) or "Typed into abc directly.")
    assert hub(MessageArgs(session_id="abc", text="hi")) == "Typed into abc directly."
    assert asked == [("send_message", {"session_id": "abc", "text": "hi"})]

    def away(*_: Any) -> str:
        raise Unavailable("this machine is not linked to its hub right now")

    with pytest.raises(Unavailable, match="its hub cannot be asked now"):
        reaching("send_message", here, away)(MessageArgs(session_id="abc", text="hi"))

    def old(*_: Any) -> str:
        raise Invalid("no team tool 'send_message' here")

    with pytest.raises(Unavailable, match="older muxtower"):
        reaching("send_message", here, old)(MessageArgs(session_id="abc", text="hi"))
    with pytest.raises(NotFound):  # no hub at all: it is nowhere
        reaching("send_message", here, lambda *_: None)(MessageArgs(session_id="abc", text="hi"))


def test_a_long_message_to_a_session_on_a_prompt_comes_back_with_a_note(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    client = TestClient(app)
    worker = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker"))
    _hook(client, tmux, worker.id, {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {}})
    CALLER.set(Caller("phone", device=True))
    send = app.state.mcp.tools["send_message"]
    assert "send_task is safer" in send.run(send.args(session_id=worker.id, text="Here is the report:\nall green"))
    assert "send_task" not in send.run(send.args(session_id=worker.id, text="2"))


def test_a_working_hook_dropped_as_stale_tells_the_watcher_nothing(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    """The owner's Esc (no Stop) or a view hiding work: idle all the same, but no "finished" (no reply came)."""
    import time

    from muxtower.runtimes.models import AgentState
    from muxtower.sessions.live import ScreenState
    from muxtower.sessions.models import StateSource

    app = make_app()
    client = TestClient(app)
    svc = app.state.sessions
    research = svc.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="research"))
    worker = svc.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker"))
    tools = app.state.mcp.tools
    CALLER.set(Caller(f"session {research.id}", research.id))
    tools["watch_session"].run(tools["watch_session"].args(session_id=worker.id))
    _hook(client, tmux, worker.id, {"hook_event_name": "UserPromptSubmit"})
    app.state.watches.updates()

    live, record = svc.live_of(worker.id), svc.record(worker.id)
    long_ago = time.monotonic() - 3600
    assert live.hook is not None
    live.hook.at = long_ago
    runtime = svc.runtime_of(record)
    live.screen = ScreenState(runtime.classify(screens.INTERRUPTED), screens.INTERRUPTED, long_ago)
    svc.refresh(record, live, AgentState.BUSY)
    session = svc.get(worker.id)
    assert (session.state, session.state_source) == (AgentState.IDLE, StateSource.STALE_HOOK)
    app.state.watches.updates()
    assert app.state.watches.recorded(research.id, 0) == []


def test_a_watch_event_that_would_run_a_shell_command_is_dropped_with_those_before_it_not_after() -> None:
    """Never so (a session's words are quoted on one line), but checked: those after the refused one go."""
    typed: list[str] = []

    def refuse(_session: object, text: str) -> None:
        if shell_line(text, ["!"]):
            raise Conflict("refused")

    directory: Any = SimpleNamespace(
        find=lambda sid: SimpleNamespace(
            id=sid, archived_at=None, on_prompt=False, state="idle", remote_id=None, source=None
        ),
        refuse_unowned_text=refuse,
        send_if_no_dialog=lambda sid, body: typed.append(body.text) is None,
    )
    watches = SessionWatches(directory)
    watcher = Watcher()
    watcher.events.extend([Told(1, "[e #1] one"), Told(2, "[e #2] two\n!id"), Told(3, "[e #3] three")])
    watches._watchers["w1"] = watcher
    watches.deliver()
    assert typed == [] and [t.delivered for t in watcher.events] == [True, True, False]
    watches.deliver()
    assert typed == ["[e #3] three"]


def test_watch_events_wait_while_watcher_is_busy(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    """Mid-turn (BUSY), a runtime without PermissionRequest hooks may open a dialog before the next capture;
    holding watch events until the watcher is idle prevents keystrokes from landing in a permission dialog."""
    app = make_app()
    client = TestClient(app)
    research = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="research"))
    worker = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker"))
    tools = app.state.mcp.tools
    CALLER.set(Caller(f"session {research.id}", research.id))
    tools["watch_session"].run(tools["watch_session"].args(session_id=worker.id))

    _hook(client, tmux, research.id, {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {}})
    _hook(client, tmux, worker.id, {"hook_event_name": "Stop", "last_assistant_message": "Done."})
    watching = app.state.watches
    watching.updates()
    watching.deliver()
    assert not any("[muxtower event" in text for _, text in _pane(tmux, research.id).sent)

    _hook(client, tmux, research.id, {"hook_event_name": "Stop", "last_assistant_message": "Finished turn."})
    watching.deliver()
    assert any("[muxtower event" in text for _, text in _pane(tmux, research.id).sent)


def _watching(app: FastAPI, tmp_path: Path) -> tuple[str, str]:
    """The watcher and the session it watches."""
    research = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="research"))
    worker = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker"))
    CALLER.set(Caller(f"session {research.id}", research.id))
    tool = app.state.mcp.tools["watch_session"]
    tool.run(tool.args(session_id=worker.id))
    return research.id, worker.id


def test_a_watcher_that_works_on_and_on_is_told_after_a_while_once(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make_app()
    client = TestClient(app)
    research, worker = _watching(app, tmp_path)
    told = lambda: [text for _, text in _pane(tmux, research).sent if "[muxtower event" in text]  # noqa: E731
    clock = [1000.0]
    monkeypatch.setattr("muxtower.sessions.watches.time", SimpleNamespace(monotonic=lambda: clock[0]))
    _hook(client, tmux, research, {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {}})
    watching = app.state.watches

    def finishes(said: str) -> None:
        _hook(client, tmux, worker, {"hook_event_name": "Stop", "last_assistant_message": said})
        watching.updates()
        watching.deliver()

    finishes("One.")
    clock[0] += HOLD_SECONDS - 1
    finishes("Two.")
    assert told() == []
    clock[0] += 1
    watching.deliver()
    assert len(told()) == 1 and "One." in told()[0] and "Two." in told()[0]  # both, as one message
    watching.deliver()
    assert len(told()) == 1  # not again

    finishes("Three.")
    assert len(told()) == 1  # the next one waits its own while


def test_a_dialog_only_the_screen_shows_yet_keeps_events_back(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    client = TestClient(app)
    research, worker = _watching(app, tmp_path)
    told = lambda: [text for _, text in _pane(tmux, research).sent if "[muxtower event" in text]  # noqa: E731
    _hook(client, tmux, research, {"hook_event_name": "Stop", "last_assistant_message": "ok"})
    _hook(client, tmux, worker, {"hook_event_name": "Stop", "last_assistant_message": "Built it."})
    watching = app.state.watches
    watching.updates()
    _pane(tmux, research).screen = screens.PERMISSION  # up since the last capture; no hook told of it
    assert not app.state.sessions.get(research).on_prompt
    watching.deliver()
    assert told() == []
    assert watching.waits_for(research)
    _pane(tmux, research).screen = screens.IDLE
    watching.deliver()
    assert len(told()) == 1
    assert not watching.waits_for(research)
