import time
from typing import Any
from unittest.mock import ANY

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from muxtower.auth.stream_cookie import COOKIE_NAME
from muxtower.errors import NotFound
from muxtower.sessions.models import Conversation, ConversationItem, ConversationNews
from muxtower.terminal import stream


def _token(auth: dict[str, str]) -> str:
    return auth["Authorization"].removeprefix("Bearer ")


def _expect_sessions(ws) -> None:  # type: ignore[no-untyped-def]
    ws.send_json({"type": "subscribe", "topic": "sessions"})
    assert ws.receive_json() == {"type": "sessions", "sessions": []}


def test_subprotocol_auth(client: TestClient, auth: dict[str, str]) -> None:
    with client.websocket_connect("/v1/stream", subprotocols=["muxtower", f"bearer.{_token(auth)}"]) as ws:
        assert ws.accepted_subprotocol == "muxtower"
        _expect_sessions(ws)


def test_plain_token_parameter_is_not_a_credential(client: TestClient, auth: dict[str, str]) -> None:
    # Gates in front treat ?token= as a guess; muxtower never uses that name.
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(f"/v1/stream?token={_token(auth)}") as ws:
        ws.receive_json()


def test_query_token_fallback(client: TestClient, auth: dict[str, str]) -> None:
    with client.websocket_connect(f"/v1/stream?access_token={_token(auth)}") as ws:
        _expect_sessions(ws)


def test_rejects_without_token(client: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/v1/stream?access_token=nope") as ws:
        ws.receive_json()


def test_cookie_only_for_same_origin(client: TestClient, auth: dict[str, str]) -> None:
    res = client.post("/v1/stream/cookie", headers=auth)
    assert res.status_code == 204
    set_cookie = res.headers["set-cookie"]
    assert "HttpOnly" in set_cookie and "SameSite=strict" in set_cookie and "Path=/v1/stream" in set_cookie
    cookie = {"cookie": f"{COOKIE_NAME}={client.cookies.get(COOKIE_NAME)}"}
    client.cookies.clear()

    with client.websocket_connect("/v1/stream", headers={**cookie, "origin": "http://testserver"}) as ws:
        _expect_sessions(ws)
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/v1/stream", headers={**cookie, "origin": "https://evil.example"}) as ws,
    ):
        ws.receive_json()


def test_cookie_dies_with_the_device(app: FastAPI, client: TestClient, auth: dict[str, str]) -> None:
    client.post("/v1/stream/cookie", headers=auth)
    cookie = {"cookie": f"{COOKIE_NAME}={client.cookies.get(COOKIE_NAME)}", "origin": "http://testserver"}
    client.cookies.clear()
    app.state.tokens.revoke("phone")
    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/v1/stream", headers=cookie) as ws:
        ws.receive_json()


def test_bad_message_gets_error_frame(client: TestClient, auth: dict[str, str]) -> None:
    with client.websocket_connect(f"/v1/stream?access_token={_token(auth)}") as ws:
        ws.send_json({"type": "subscribe", "topic": "nope"})
        assert ws.receive_json()["type"] == "error"


def test_a_ping_is_answered_so_a_client_can_tell_a_dead_connection(client: TestClient, auth: dict[str, str]) -> None:
    with client.websocket_connect("/v1/stream", subprotocols=["muxtower", f"bearer.{_token(auth)}"]) as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}
        ws.send_json({"type": "nope"})
        assert ws.receive_json()["type"] == "error"
        _expect_sessions(ws)  # still subscribes as before


class _NotYet:
    """A directory that knows the session only once `known` is set (a hub just restarted)."""

    def __init__(self, real: Any) -> None:
        self.real, self.known, self.reads = real, False, 0

    def conversation(self, session_id: str, after: int, limit: int) -> Conversation:
        self.reads += 1
        if not self.known:
            raise NotFound("no such session")
        items = [ConversationItem(seq=16, kind="prompt", text="hi")]
        return Conversation(session_id=session_id, items=items, latest_seq=16)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.real, name)


def _pending_waits(app: FastAPI) -> int:
    return len(app.state.bus._subscribers.get("sessions", ()))


def test_a_conversation_not_known_yet_is_sent_once_it_is(
    app: FastAPI, client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Just after a restart the app subscribes again before the session is known: an error frame that names
    # it, then, once the session list changes and it can be read, its latest items and the live ones, with
    # nothing else asked.
    directory = _NotYet(app.state.directory)
    monkeypatch.setattr(app.state, "directory", directory)
    monkeypatch.setattr(stream, "RETRY_SECONDS", (30.0,))  # only the session list's change wakes it here
    with client.websocket_connect(f"/v1/stream?access_token={_token(auth)}") as ws:
        ws.send_json({"type": "subscribe", "topic": "conversation", "session_id": "later"})
        error = ws.receive_json()
        assert error == {"type": "error", "message": "no such session", "topic": "conversation", "session_id": "later"}
        directory.known = True
        ws.portal.call(lambda: app.state.bus.publish("sessions", None))
        frame = ws.receive_json()
        assert frame == {"type": "conversation", "session_id": "later", "items": [ANY], "thread": None}
        assert frame["items"][0]["text"] == "hi"
        news = ConversationNews([ConversationItem(seq=32, kind="reply", text="hello")])
        ws.portal.call(lambda: app.state.bus.publish("conversation:later", news))
        assert [i["seq"] for i in ws.receive_json()["items"]] == [32]
        # A transcript's news say which conversation they are of: the app reads another one again, in place of all.
        clear = ConversationNews([ConversationItem(seq=32, kind="prompt", text="/clear")], thread="t2")
        ws.portal.call(lambda: app.state.bus.publish("conversation:later", clear))
        assert ws.receive_json() == {"type": "conversation", "session_id": "later", "items": [ANY], "thread": "t2"}


def test_a_pending_conversation_is_tried_again_at_bounded_waits_and_forgotten_on_close(
    app: FastAPI, client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = _NotYet(app.state.directory)
    monkeypatch.setattr(app.state, "directory", directory)
    monkeypatch.setattr(stream, "RETRY_SECONDS", (0.01, 0.02))  # the last wait repeats: never longer
    monkeypatch.setattr(stream, "RETRY_FLOOR_SECONDS", 0.0)
    before = _pending_waits(app)
    with client.websocket_connect(f"/v1/stream?access_token={_token(auth)}") as ws:
        ws.send_json({"type": "subscribe", "topic": "conversation", "session_id": "later"})
        assert ws.receive_json()["type"] == "error"
        deadline = time.monotonic() + 5
        while directory.reads < 6 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert directory.reads >= 6  # tried again, and again, with no change to the session list
        assert _pending_waits(app) == before + 1
        directory.known = True
        assert ws.receive_json()["type"] == "conversation"  # then read: no longer pending
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}
        assert _pending_waits(app) == before

        directory.known = False
        ws.send_json({"type": "subscribe", "topic": "conversation", "session_id": "gone"})
        assert ws.receive_json()["type"] == "error"
        assert _pending_waits(app) == before + 1
    deadline = time.monotonic() + 5
    while _pending_waits(app) != before and time.monotonic() < deadline:
        time.sleep(0.01)
    assert _pending_waits(app) == before  # the connection closed: nothing kept trying
    reads = directory.reads
    time.sleep(0.1)
    assert directory.reads == reads


def test_a_pending_conversation_is_read_at_most_once_a_floor_however_often_the_list_changes(
    app: FastAPI, client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # A busy hub publishes its session list most ticks: each change does not cost a read (a node's).
    directory = _NotYet(app.state.directory)
    monkeypatch.setattr(app.state, "directory", directory)
    monkeypatch.setattr(stream, "RETRY_SECONDS", (30.0,))
    monkeypatch.setattr(stream, "RETRY_FLOOR_SECONDS", 0.25)
    with client.websocket_connect(f"/v1/stream?access_token={_token(auth)}") as ws:
        ws.send_json({"type": "subscribe", "topic": "conversation", "session_id": "later"})
        assert ws.receive_json()["type"] == "error"
        start = time.monotonic()
        while time.monotonic() - start < 0.6:
            ws.portal.call(lambda: app.state.bus.publish("sessions", None))
            time.sleep(0.01)
        elapsed = time.monotonic() - start
        # The subscribe's own read, then one per floor at most (and at least one: the list did change).
        assert 2 <= directory.reads <= 2 + int(elapsed / 0.25)
        directory.known = True
        ws.portal.call(lambda: app.state.bus.publish("sessions", None))
        assert ws.receive_json()["type"] == "conversation"


def test_an_unknown_conversation_still_gets_its_items(app: FastAPI, client: TestClient, auth: dict[str, str]) -> None:
    # Just after a restart the app subscribes again before the session is known: it answers with an error,
    # and its items still come once they are published.
    with client.websocket_connect(f"/v1/stream?access_token={_token(auth)}") as ws:
        ws.send_json({"type": "subscribe", "topic": "conversation", "session_id": "later"})
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}  # the subscription was handled before this
        news = ConversationNews([ConversationItem(seq=7, kind="prompt", text="hello")])
        ws.portal.call(lambda: app.state.bus.publish("conversation:later", news))
        frame = ws.receive_json()
        assert frame["type"] == "conversation" and frame["session_id"] == "later"
        assert [i["seq"] for i in frame["items"]] == [7]
