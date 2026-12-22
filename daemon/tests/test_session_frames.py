"""The stream's session list: made once for every client, exactly the frame the contract says, and not sent again to a
client whose last one it equals, but for one a little later."""

import asyncio
import json
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.infra.bus import EventBus
from muxtower.sessions.models import CreateSession, Session, UpdateSession
from muxtower.terminal import stream
from muxtower.terminal.session_frames import SessionFrames
from muxtower.terminal.stream import SessionsFrame, StreamSubscribe


def _some(app: FastAPI, tmp_path: Path) -> list[Session]:
    create = app.state.sessions.create
    made = [create(CreateSession(runtime="claude", cwd=str(tmp_path), name=n)).id for n in ('a "b"', "é 漢", "c", "d")]
    for sid in made[2:]:
        app.state.archiver.archive(sid)
    found: list[Session] = app.state.directory.list()
    assert len([s for s in found if s.archived_at]) == 2
    return found


def test_the_text_is_the_frame_s_own_and_made_once_per_list(
    make_app: Callable[..., FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make_app()
    frames = SessionFrames()
    assert frames.text([]) == SessionsFrame(sessions=[]).model_dump_json()
    listed = _some(app, tmp_path)
    made: list[str] = []
    dump = Session.model_dump_json
    monkeypatch.setattr(Session, "model_dump_json", lambda self, **kw: made.append(self.id) or dump(self, **kw))
    text = frames.text(listed)
    assert text == SessionsFrame(sessions=listed).model_dump_json()
    assert frames.text(list(listed)) is text and len(made) == 4  # another client's copy of the same list
    again = app.state.directory.list()
    made.clear()
    assert frames.text(again) == SessionsFrame(sessions=again).model_dump_json()
    assert sorted(made) == sorted(s.id for s in again if not s.archived_at)  # the archived ones as they were
    changed = [s.model_copy(update={"name": "new"}) if s.archived_at else s for s in again]
    assert frames.text(changed) == SessionsFrame(sessions=changed).model_dump_json()
    assert frames.text(changed[:2]) == SessionsFrame(sessions=changed[:2]).model_dump_json()


def _open(client: TestClient, auth: dict[str, str]) -> Any:
    token = auth["Authorization"].removeprefix("Bearer ")
    return client.websocket_connect("/v1/stream", subprotocols=["muxtower", f"bearer.{token}"])


def _tell(app: FastAPI, ws: Any) -> None:
    ws.portal.call(lambda: app.state.bus.publish("sessions", None))


def _pong_next(ws: Any) -> None:
    """Nothing was sent before the answer to a ping sent now, once the writer had time to."""
    import time

    time.sleep(0.3)
    ws.send_json({"type": "ping"})
    assert ws.receive_json() == {"type": "pong"}


def test_each_client_is_sent_what_differs_from_its_own_last_list(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmp_path: Path
) -> None:
    sid = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="one")).id
    subscribe = {"type": "subscribe", "topic": "sessions"}
    with _open(client, auth) as first:
        first.send_json(subscribe)
        assert [s["name"] for s in first.receive_json()["sessions"]] == ["one"]
        _tell(app, first)
        _pong_next(first)  # equal: not sent
        app.state.directory.update(sid, UpdateSession(name="two"))
        with _open(client, auth) as second:
            second.send_json(subscribe)  # its first: whole, though made for nobody else
            assert [s["name"] for s in second.receive_json()["sessions"]] == ["two"]
            _tell(app, first)  # new to the first client, not to the second
            assert [s["name"] for s in first.receive_json()["sessions"]] == ["two"]
            _pong_next(second)
            second.send_json(subscribe)  # asked for again: always answered
            assert [s["name"] for s in second.receive_json()["sessions"]] == ["two"]


def test_a_list_not_sent_for_being_equal_is_sent_a_little_later(
    app: FastAPI, client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stream, "OWED_SECONDS", 1.0)
    with _open(client, auth) as ws:
        ws.send_json({"type": "subscribe", "topic": "sessions"})
        first = ws.receive_json()
        _tell(app, ws)
        _pong_next(ws)
        assert ws.receive_json() == first  # with nothing else told
        _pong_next(ws)  # once: nothing owed any more
        assert json.dumps(first) == json.dumps({"type": "sessions", "sessions": []})


@pytest.mark.parametrize("slow", ["reading", "sending"])
async def test_a_list_published_during_a_subscribe_is_not_overtaken_by_the_older_one(slow: str) -> None:
    """The subscribe's answer and the published lists come from two tasks. Here the subscribe's is slow, once: its list
    is read, or on its way out, when a newer one is published."""
    listed, sent = ["old"], []
    began, go_on = asyncio.Event(), asyncio.Event()
    loop, held = asyncio.get_running_loop(), threading.Event()

    def read() -> str:
        found = listed[0]
        if slow == "reading" and not began.is_set():
            loop.call_soon_threadsafe(began.set)
            held.wait(5)
        return found

    async def send_text(text: str) -> None:
        sent.append(text)
        if slow == "sending" and len(sent) == 1:
            began.set()
            await go_on.wait()

    bus = EventBus()
    frames = SimpleNamespace(text=lambda found: found)
    state = SimpleNamespace(bus=bus, directory=SimpleNamespace(list=read), session_frames=frames)
    ws: Any = SimpleNamespace(app=SimpleNamespace(state=state), send_text=send_text)
    connection = stream._Connection(ws)
    writer = asyncio.create_task(connection.writer())
    subscribe = asyncio.create_task(connection.handle(StreamSubscribe(type="subscribe", topic="sessions")))
    try:
        await asyncio.wait_for(began.wait(), 5)
        listed[0] = "new"
        bus.publish("sessions", None)
        await asyncio.sleep(0.2)  # time for the writer to send it first, were it let
        held.set()
        go_on.set()
        await asyncio.wait_for(subscribe, 5)
        await asyncio.sleep(0.2)
        assert sent == ["old", "new"]
        bus.publish("sessions", None)
        await asyncio.sleep(0.2)
        assert sent == ["old", "new"]  # equal to the one sent last: skipped
        listed[0] = "old"  # equal to the subscribe's, which is not what the client has
        bus.publish("sessions", None)
        await asyncio.sleep(0.2)
        assert sent == ["old", "new", "old"]
    finally:
        held.set()
        writer.cancel()
        subscribe.cancel()
