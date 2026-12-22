"""The stream's session list: made once for every client, exactly the frame the contract says, and not sent again to a
client whose last one it equals, but for one a little later."""

import asyncio
import json
import random
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.infra.bus import BACKLOG, EventBus
from muxtower.sessions.models import CreateSession, Session, UpdateSession
from muxtower.terminal import stream
from muxtower.terminal.session_frames import SessionFrames, Snapshot, _changes
from muxtower.terminal.stream import SessionsChangesFrame, SessionsFrame, StreamSubscribe


def _some(app: FastAPI, tmp_path: Path) -> list[Session]:
    create = app.state.sessions.create
    made = [create(CreateSession(runtime="claude", cwd=str(tmp_path), name=n)).id for n in ('a "b"', "é 漢", "c", "d")]
    for sid in made[2:]:
        app.state.archiver.archive(sid)
    found: list[Session] = app.state.directory.list()
    assert len([s for s in found if s.archived_at]) == 2
    return found


def _whole(frames: SessionFrames, sessions: list[Session]) -> str:
    return frames.whole(frames.snapshot(sessions))


def _as_it_was(sessions: list[Session]) -> str:
    """The frame before there were changes, written out: no `seq` in it, not even a null one."""
    return '{"type":"sessions","sessions":[' + ",".join(s.model_dump_json() for s in sessions) + "]}"


def test_the_text_is_the_frame_s_own_and_made_once_per_list(
    make_app: Callable[..., FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make_app()
    frames = SessionFrames()
    assert _whole(frames, []) == '{"type":"sessions","sessions":[]}'
    listed = _some(app, tmp_path)
    expected = _as_it_was(listed)
    made: list[str] = []
    dump = Session.model_dump_json
    monkeypatch.setattr(Session, "model_dump_json", lambda self, **kw: made.append(self.id) or dump(self, **kw))
    assert _whole(frames, listed) == expected
    assert _whole(frames, list(listed)) == expected and len(made) == 4  # another client's copy of the same list
    numbered = frames.whole(frames.snapshot(listed), numbered=True)
    assert numbered == SessionsFrame(sessions=listed, seq=frames.snapshot(listed).seq).model_dump_json()
    again = app.state.directory.list()
    made.clear()
    text = _whole(frames, again)
    assert sorted(made) == sorted(s.id for s in again if not s.archived_at)  # the archived ones as they were
    assert text == _as_it_was(again)
    changed = [s.model_copy(update={"name": "new"}) if s.archived_at else s for s in again]
    assert _whole(frames, changed) == _as_it_was(changed)
    assert _whole(frames, changed[:2]) == _as_it_was(changed[:2])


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
    frames = SimpleNamespace(
        snapshot=lambda found: Snapshot(1, (found,), (found,)), whole=lambda snapshot, numbered: snapshot.ids[0]
    )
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


# --- changes ---------------------------------------------------------------------------------------------------------

CASES = Path(__file__).with_name("session_changes.json")  # the app's rule is held to them too (sessions-base.test.ts)


def _applied(held: list[dict[str, Any]], frame: dict[str, Any]) -> list[dict[str, Any]]:
    """The rule of `SessionsChangesFrame`, as a client follows it."""
    changed = {s["id"]: s for s in frame["changed"]}
    made = [changed.pop(s["id"], s) for s in held if s["id"] not in frame["removed"]] + list(changed.values())
    if frame["order"] is not None:
        by_id = {s["id"]: s for s in made}
        assert sorted(by_id) == sorted(frame["order"])
        made = [by_id[sid] for sid in frame["order"]]
    return made


def _snapshot(seq: int, sessions: list[dict[str, Any]]) -> Snapshot:
    texts = tuple(json.dumps(s, separators=(",", ":"), ensure_ascii=False) for s in sessions)
    return Snapshot(seq, tuple(s["id"] for s in sessions), texts)


def _cases() -> dict[str, Any]:
    """A list as it goes on, step by step: sessions started, changed, ended, moved, two at once, and nothing at all."""
    chance = random.Random(7)  # noqa: S311 - the same cases each time
    words = "what it said last, which is most of a session's text"
    first = held = [{"id": f"s{i}", "name": f"session {i}", "text": words} for i in range(8)]
    steps, made = [], 8
    for seq in range(2, 27):
        now = [dict(s) for s in held]
        kinds = chance.choices(["start", "change", "end", "move"], weights=[3, 6, 3, 2], k=2)
        for what in kinds if seq != 9 else []:  # once, nothing at all
            at = chance.randrange(len(now))
            if what == "start":
                now.insert(chance.choice([0, at, len(now)]), {"id": f"s{made}", "name": "new", "text": words})
                made += 1
            elif what == "change":
                now[at] = now[at] | {"name": f'renamed "{seq}" 漢'}
            elif what == "end" and len(now) > 5:
                del now[at]
            elif what == "move":
                now.insert(0, now.pop(at))
        text = _changes(_snapshot(seq - 1, held), _snapshot(seq, now))
        assert text is not None
        steps.append({"frame": json.loads(text), "list": now})
        held = now
    return {"first": first, "steps": steps}


def test_changes_make_the_next_list_of_the_last() -> None:
    """The cases are kept for the app's test: delete the file and run this to write them again."""
    cases = _cases()
    held = cases["first"]
    for step in cases["steps"]:
        held = _applied(held, step["frame"])
        assert held == step["list"]
    frames = [step["frame"] for step in cases["steps"]]
    assert any(f["order"] for f in frames) and any(f["order"] is None and f["changed"] for f in frames)
    assert any(f["removed"] for f in frames) and any(not (f["changed"] or f["removed"] or f["order"]) for f in frames)
    if not CASES.exists():
        CASES.write_text(json.dumps(cases, ensure_ascii=False) + "\n")
    assert json.loads(CASES.read_text()) == cases


def test_changes_are_the_frame_s_own_or_the_whole_list(app: FastAPI, tmp_path: Path) -> None:
    frames, listed = SessionFrames(), _some(app, tmp_path)
    first = frames.snapshot(listed)
    renamed = [listed[0].model_copy(update={"name": "new"}), *listed[1:]]
    second = frames.snapshot(renamed)
    expected = SessionsChangesFrame(base=first.seq, seq=second.seq, changed=renamed[:1], removed=[], order=None)
    assert frames.changes(first, second) == expected.model_dump_json()
    # Back as it was: another number, nothing in it.
    third = frames.snapshot(list(listed))
    assert third.seq not in (first.seq, second.seq) and third.same(first)
    nothing = SessionsChangesFrame(base=first.seq, seq=third.seq, changed=[], removed=[], order=None)
    assert frames.changes(first, third) == nothing.model_dump_json()
    assert set(frames._changes) == {first.seq}  # only what makes the latest is kept
    # Not the latest any more, asked by a client that read it before: the same answer, and nothing kept of it.
    assert frames.changes(first, second) == expected.model_dump_json()
    assert set(frames._changes) == {first.seq}
    assert json.loads(frames.changes(first, third)) == json.loads(nothing.model_dump_json())
    everything = frames.snapshot([s.model_copy(update={"name": "all"}) for s in listed])
    assert frames.changes(third, everything) == frames.whole(everything, numbered=True)  # as large: whole
    twice = frames.snapshot([*renamed, renamed[0]])
    assert frames.changes(second, twice) == frames.whole(twice, numbered=True)  # an id twice: whole
    after = frames.snapshot(renamed)
    assert frames.changes(twice, after) == frames.whole(after, numbered=True)


class _Phone:
    """A client that takes changes, holding only what frames gave it."""

    def __init__(self, ws: Any) -> None:
        self.ws, self.seq, self.held = ws, None, []

    def subscribe(self, changes: bool = True) -> dict[str, Any]:
        self.ws.send_json({"type": "subscribe", "topic": "sessions", "changes": changes})
        return self.receive()

    def receive(self) -> dict[str, Any]:
        frame = self.ws.receive_json()
        if frame["type"] == "sessions":
            self.held, self.seq = frame["sessions"], frame.get("seq")
        else:
            assert frame["type"] == "sessions_changes" and frame["base"] == self.seq
            self.held, self.seq = _applied(self.held, frame), frame["seq"]
        return frame

    def names(self) -> list[str]:
        return sorted(s["name"] for s in self.held)


@pytest.fixture
def six(app: FastAPI, tmp_path: Path) -> list[str]:
    create = app.state.sessions.create
    return [create(CreateSession(runtime="claude", cwd=str(tmp_path), name=f"s{i}")).id for i in range(6)]


def test_clients_at_different_points_each_come_to_the_list_as_it_is(
    app: FastAPI, client: TestClient, auth: dict[str, str], six: list[str]
) -> None:
    rename = lambda sid, name: app.state.directory.update(sid, UpdateSession(name=name))  # noqa: E731
    with _open(client, auth) as one, _open(client, auth) as other, _open(client, auth) as old:
        first, second = _Phone(one), _Phone(other)
        assert first.subscribe()["type"] == "sessions" and first.seq is not None
        rename(six[0], "a")
        assert second.subscribe()["type"] == "sessions"
        old.send_json({"type": "subscribe", "topic": "sessions"})
        assert "seq" not in old.receive_json()
        rename(six[1], "b")
        _tell(app, one)
        assert [s["name"] for s in first.receive()["changed"]] == ["a", "b"]  # both, from the list it had
        assert [s["name"] for s in second.receive()["changed"]] == ["b"]
        assert first.names() == second.names() == ["a", "b", "s2", "s3", "s4", "s5"]
        frame = old.receive_json()
        assert frame["type"] == "sessions" and "seq" not in frame and frame["sessions"] == first.held
        assert first.subscribe()["type"] == "sessions"  # asked for again: whole
        # No longer changes, on the same connection (the app's way out of changes that do not fit): whole ones.
        assert "seq" not in second.subscribe(changes=False)
        rename(six[2], "c")
        _tell(app, one)
        assert first.receive()["type"] == "sessions_changes"
        frame = second.receive()
        assert frame["type"] == "sessions" and "seq" not in frame
        assert first.held == second.held


def test_an_owed_list_is_an_empty_change_from_what_the_client_holds(
    app: FastAPI, client: TestClient, auth: dict[str, str], six: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stream, "OWED_SECONDS", 1.0)
    kept = app.state.directory.list()
    listed = {"now": kept}
    monkeypatch.setattr(app.state.directory, "list", lambda: listed["now"][:])
    with _open(client, auth) as ws, _open(client, auth) as other:
        phone, second = _Phone(ws), _Phone(other)
        phone.subscribe()
        had = phone.seq
        # Another client is sent the list between, so that the same one again has another number.
        listed["now"] = [kept[0].model_copy(update={"name": "between"}), *kept[1:]]
        second.subscribe()
        listed["now"] = kept
        _tell(app, ws)
        assert [s["name"] for s in second.receive()["changed"]] == [kept[0].name]
        _pong_next(ws)  # equal to what it holds: not sent now
        frame = phone.receive()  # but a little later, empty
        assert frame["base"] == had != frame["seq"]
        assert (frame["changed"], frame["removed"], frame["order"]) == ([], [], None)
        listed["now"] = [kept[0].model_copy(update={"name": "after"}), *kept[1:]]
        _tell(app, ws)
        assert [s["name"] for s in phone.receive()["changed"]] == ["after"]  # `_Phone` checks its base


def test_a_session_started_and_one_archived_come_with_the_order(
    app: FastAPI, client: TestClient, auth: dict[str, str], six: list[str], tmp_path: Path
) -> None:
    """The new one is listed among the live ones and the archived one after them: neither is where a client would put
    it by itself."""
    app.state.archiver.archive(six[5])
    with _open(client, auth) as ws:
        phone = _Phone(ws)
        phone.subscribe()
        started = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="started")).id
        app.state.archiver.archive(six[0])
        _tell(app, ws)
        frame = phone.receive()
        while started not in [s["id"] for s in phone.held] or not all(
            s["archived_at"] for s in phone.held if s["id"] == six[0]
        ):
            frame = phone.receive()
        assert frame["type"] == "sessions_changes" and frame["order"] == [s["id"] for s in phone.held]
        assert {started, six[0]} <= {s["id"] for s in frame["changed"]}
        made = phone.held
        assert phone.subscribe()["type"] == "sessions"
        assert made == phone.held  # as the whole list has it


def test_a_renamed_machine_is_shown_so_on_archived_sessions_too(
    app: FastAPI, client: TestClient, auth: dict[str, str], six: list[str]
) -> None:
    """In the changes, over HTTP and by id; the archived ones of other machines stay the objects they were, whose text
    the stream keeps."""
    hub, (node, _) = app.state.daemon_name, app.state.nodes.claim("build-box")
    label = lambda machine, to: client.patch(f"/v1/machines/{machine}", headers=auth, json={"label": to})  # noqa: E731
    label(hub, "Old desk")
    live, here, there = six[0], six[1], six[2]
    for sid in (here, there):
        app.state.archiver.archive(sid)  # kept with the label of then
    store = app.state.directory.archive_store
    store.keep(store.get(there).model_copy(update={"machine": node, "machine_label": None}), None, [])

    def shown(sessions: list[dict[str, Any]]) -> dict[str, tuple[str, str | None]]:
        return {s["id"]: (s["machine"], s["machine_label"]) for s in sessions if s["id"] in (live, here, there)}

    def everywhere(phone: _Phone) -> dict[str, tuple[str, str | None]]:
        listed = shown(client.get("/v1/sessions", headers=auth).json())
        assert listed == shown(phone.held)
        assert listed == shown([client.get(f"/v1/sessions/{sid}", headers=auth).json() for sid in listed])
        return listed

    def told(phone: _Phone) -> set[str]:
        frame = phone.receive()
        assert frame["type"] == "sessions_changes"
        return {s["id"] for s in frame["changed"]}

    objects = lambda: {s.id: s for s in app.state.directory.list()}  # noqa: E731
    with _open(client, auth) as ws:
        phone = _Phone(ws)
        phone.subscribe()
        assert everywhere(phone) == {live: (hub, "Old desk"), here: (hub, "Old desk"), there: (node, None)}
        before = objects()
        assert objects()[here] is before[here]  # nothing changed: kept
        assert label(node, "Lab").status_code == 200
        assert told(phone) == {there}
        assert everywhere(phone) == {live: (hub, "Old desk"), here: (hub, "Old desk"), there: (node, "Lab")}
        assert objects()[here] is before[here] and objects()[there] is not before[there]
        assert label(node, None).status_code == 200  # cleared: its name again
        assert told(phone) == {there} and everywhere(phone)[there] == (node, None)
    with _open(client, auth) as ws:
        phone = _Phone(ws)
        phone.subscribe()
        assert label(hub, "Desk").status_code == 200
        phone.receive()  # all but one session changed: the whole list may be the shorter
        assert everywhere(phone) == {live: (hub, "Desk"), here: (hub, "Desk"), there: (node, None)}


def test_one_change_told_after_others_were_dropped_brings_them_all(
    app: FastAPI, client: TestClient, auth: dict[str, str], six: list[str]
) -> None:
    """A client's full queue drops what is published; what it is sent next is made from the list it has."""
    with _open(client, auth) as ws:
        phone = _Phone(ws)
        phone.subscribe()

        def flood() -> None:  # in one step of the loop: the writer takes nothing meanwhile
            for i, sid in enumerate(six[:4]):
                app.state.directory.update(sid, UpdateSession(name=f"n{i}"))
            for _ in range(BACKLOG + 20):
                app.state.bus.publish("sessions", None)

        ws.portal.call(flood)
        phone.receive()
        assert phone.names() == ["n0", "n1", "n2", "n3", "s4", "s5"]
        app.state.directory.update(six[4], UpdateSession(name="n4"))
        _tell(app, ws)
        while phone.names() != ["n0", "n1", "n2", "n3", "n4", "s5"]:
            phone.receive()


async def test_a_connection_keeps_no_list_once_it_wants_none() -> None:
    sent: list[str] = []

    async def send_text(text: str) -> None:
        sent.append(text)

    frames = SessionFrames()
    state = SimpleNamespace(bus=EventBus(), directory=SimpleNamespace(list=list), session_frames=frames)
    ws: Any = SimpleNamespace(app=SimpleNamespace(state=state), send_text=send_text)
    connection = stream._Connection(ws)
    subscribe = StreamSubscribe(type="subscribe", topic="sessions", changes=True)
    await connection.handle(subscribe)
    assert connection.sent_sessions is not None and isinstance(connection.sent_sessions[0], Snapshot)
    await connection.handle(StreamSubscribe(type="unsubscribe", topic="sessions"))
    assert connection.sent_sessions is None
    await connection.send_sessions()  # one published before it said so
    assert connection.sent_sessions is None and len(sent) == 1
    await connection.handle(subscribe)
    connection.close()
    assert connection.sent_sessions is None
