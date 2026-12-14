"""A linked pane's conversation (plan commit 14): OpenCode's messages and parts as items, kept by its events,
streamed text coalesced, images inline; the session's `remote_id` is the OpenCode session it shows; approve and deny
answer only the request the owner saw (`expected`); Stop goes through the route to the server's abort. Fakes only."""

import base64
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.sessions.models import ConversationItemKind as Kind
from muxtower.sessions.models import ItemStatus, MediaSource
from muxtower.sources import linked as linked_registry
from muxtower.sources.linked import LinkedProtocol
from muxtower.sources.opencode.actions import OpenCodeActions
from muxtower.sources.opencode.items import OpenCodeItems
from muxtower.sources.opencode.ports import Event
from muxtower.sources.opencode.state import OpenCodeTracker
from tests.fakes import FakeTmux
from tests.test_interrupt import _auth, _pane
from tests.test_linked_answers import PERMISSION, Server, _up
from tests.test_linked_answers import _pane as _linked_pane
from tests.test_linked_state import RUNTIME, created, permission, status

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n").decode()


def user(mid: str, sid: str = "ses_a") -> dict[str, Any]:
    return {"id": mid, "role": "user", "sessionID": sid}


def assistant(mid: str, sid: str = "ses_a", **more: Any) -> dict[str, Any]:
    return {"id": mid, "role": "assistant", "sessionID": sid, **more}


def part(pid: str, mid: str, kind: str, sid: str = "ses_a", **more: Any) -> dict[str, Any]:
    return {"id": pid, "messageID": mid, "sessionID": sid, "type": kind, **more}


MESSAGES = [
    {"info": user("m1"), "parts": [
        part("p1", "m1", "text", text="Fix the build"),
        part("p2", "m1", "text", text="(context)", synthetic=True),
        part("p3", "m1", "file", mime="image/png", filename="shot.png", url=f"data:image/png;base64,{PNG}"),
    ]},
    {"info": assistant("m2", finish="tool-calls", time={"completed": 2}), "parts": [
        part("p4", "m2", "reasoning", text="thinking"),
        part("p5", "m2", "tool", tool="bash", state={"status": "completed", "title": "npm test", "input": {}}),
        part("p6", "m2", "tool", tool="read", state={"status": "error", "input": {"filePath": "/w/a.py"}}),
        part("p7", "m2", "step-finish"),
    ]},
    {"info": assistant("m3", finish="stop", time={"completed": 3}), "parts": [
        part("p8", "m3", "patch", files=["a.py", "b.py"]),
        part("p9", "m3", "subtask", description="look around"),
        part("p10", "m3", "file", mime="application/pdf", filename="spec.pdf", url="file:///w/spec.pdf"),
        part("p11", "m3", "text", text="Fixed."),
    ]},
    {"info": assistant("m4", error={"name": "ProviderAuthError", "data": {"message": "no key"}}), "parts": []},
]  # fmt: skip


def test_messages_and_parts_become_items() -> None:
    items = OpenCodeItems("ses_a")
    items.load(MESSAGES)
    shown = [(i.kind, i.text, i.tool_name, i.status) for i in items.after(0, 100)]
    assert shown == [
        (Kind.PROMPT, "Fix the build", None, None),
        (Kind.PROMPT, None, None, None),  # the image
        (Kind.TOOL, "npm test", "bash", ItemStatus.DONE),
        (Kind.TOOL, "/w/a.py", "read", ItemStatus.ERROR),
        (Kind.TOOL, "edited 2 files", "edit", ItemStatus.DONE),
        (Kind.TOOL, "look around", "task", ItemStatus.DONE),
        (Kind.REPLY, "file: spec.pdf", None, None),
        (Kind.REPLY, "Fixed.", None, None),
        (Kind.RESULT, None, None, ItemStatus.DONE),  # m3 ended; m2 only called tools
        (Kind.RESULT, "ProviderAuthError", None, ItemStatus.ERROR),
    ]
    image = items.after(0, 100)[1]
    assert [(m.source, m.index, m.media_type) for m in image.media] == [(MediaSource.INLINE, 0, "image/png")]
    assert items.image(image.seq, 0) == PNG
    assert items.image(image.seq, 1) is None


def test_a_part_keeps_its_seq_and_streams() -> None:
    items = OpenCodeItems("ses_a")
    items.message(assistant("m1"))
    first = items.part(part("p1", "m1", "text", text="Hel"))
    more = items.delta({"sessionID": "ses_a", "messageID": "m1", "partID": "p1", "field": "text", "delta": "lo"})
    assert first is not None and more is not None
    assert (more.seq, more.text) == (first.seq, "Hello")
    running = items.part(part("p2", "m1", "tool", tool="bash", state={"status": "running", "input": {"command": "ls"}}))
    done = items.part(part("p2", "m1", "tool", tool="bash", state={"status": "completed", "title": "ls"}))
    assert running is not None and done is not None
    assert running.seq == done.seq and (running.status, done.status) == (ItemStatus.RUNNING, ItemStatus.DONE)
    assert items.delta({"partID": "nope", "delta": "x"}) is None


def test_a_data_url_that_is_not_an_image_is_not_served() -> None:
    items = OpenCodeItems("ses_a")
    items.message(user("m1"))
    bad = items.part(part("p1", "m1", "file", mime="image/png", filename="x.png", url="data:image/png;base64,???"))
    remote = items.part(part("p2", "m1", "file", mime="image/png", filename="y.png", url="https://example.com/y.png"))
    assert bad is not None and remote is not None
    assert (bad.text, bad.media, remote.text) == ("file: x.png", [], "file: y.png")  # never fetched


def test_the_tracker_keeps_the_current_session_s_items_and_requests() -> None:
    t = OpenCodeTracker()
    t.event(created("ses_a"))
    t.load(Server_with_messages())
    thread, news, _ = t.take_news()
    assert thread == "ses_a" and len(news) == len(OpenCodeItems_loaded())
    t.event(status("ses_a", "busy"))
    t.event(permission("per_1", "ses_a"))
    t.event(Event("permission.replied", {"sessionID": "ses_a", "requestID": "per_1", "reply": "always"}))
    _, news, _ = t.take_news()
    assert [(i.kind, i.status) for i in news] == [(Kind.APPROVAL, ItemStatus.ALLOWED)]
    t.event(Event("message.part.updated", {"part": part("px", "m9", "text", sid="ses_other", text="elsewhere")}))
    assert t.take_news()[1] == []  # another session's parts are not this conversation's
    t.event(created("ses_b"))  # the TUI opened a new one: its conversation is read anew
    assert t.want_load == "ses_b" and t.conversation(0, 10) == ("ses_b", [], 0)


def Server_with_messages() -> Any:  # noqa: N802 - a fake's factory
    class Answers:
        def request(self, method: str, path: str, body: object = None, timeout: float = 5) -> Any:
            assert path == "/session/ses_a/message?limit=200"
            return MESSAGES

    return Answers()


def OpenCodeItems_loaded() -> list[Any]:  # noqa: N802
    items = OpenCodeItems("ses_a")
    return items.load(MESSAGES)


# --- through the app -------------------------------------------------------------------------------------------------


@pytest.fixture
def linked_app(make_app: Callable[..., FastAPI], tmp_path: Path) -> FastAPI:
    (tmp_path / "config" / "runtimes").mkdir(parents=True)
    (tmp_path / "config" / "runtimes" / "linked.toml").write_text(RUNTIME)
    return make_app()


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Server:
    fake = Server()
    protocol = LinkedProtocol("opencode", "--hostname", fake.client, OpenCodeTracker, OpenCodeActions)  # type: ignore[arg-type]
    monkeypatch.setitem(linked_registry.LINKED_PROTOCOLS, "opencode", protocol)
    return fake


def test_the_conversation_its_remote_id_and_its_news(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    published: list[tuple[str, Any]] = []
    linker = linked_app.state.sessions.linker
    session_id, link = _up(linked_app, tmux, tmp_path, created("ses_a"))
    linker = linked_app.state.sessions.linker
    linker.news = lambda topic, news: published.append((topic, news))
    directory = linked_app.state.directory
    assert directory.get(session_id).remote_id == "ses_a"
    link.on_event(Event("message.updated", {"info": assistant("m1")}))
    link.on_event(Event("message.part.updated", {"part": part("p1", "m1", "text", text="Hi")}))
    conversation = directory.conversation(session_id, 0, 50)
    assert (conversation.thread, [i.text for i in conversation.items]) == ("ses_a", ["Hi"])
    assert published[-1][0] == f"conversation:{session_id}"
    assert [i.text for i in published[-1][1].items] == ["Hi"]
    now = [10.0]
    linker.clock = lambda: now[0]
    linker._streamed[session_id] = (now[0], None)
    sent = len(published)
    link.on_event(Event("message.part.delta", {"sessionID": "ses_a", "partID": "p1", "field": "text", "delta": "!"}))
    assert len(published) == sent  # streamed text waits a moment (a timer sends it)
    linker._streamed[session_id][1].cancel()
    now[0] += 1
    link.on_event(Event("message.part.delta", {"sessionID": "ses_a", "partID": "p1", "field": "text", "delta": "?"}))
    assert [i.text for i in published[-1][1].items] == ["Hi!?"]
    link.on_event(Event("message.updated", {"info": user("m2")}))
    link.on_event(Event("message.part.updated", {"part": part("p2", "m2", "file", mime="image/png",
                                                               url=f"data:image/png;base64,{PNG}")}))  # fmt: skip
    seq = directory.conversation(session_id, 0, 50).items[-1].seq
    assert directory._inline_data(session_id, seq, 0) == PNG


def test_approve_and_deny_answer_only_the_request_the_owner_saw(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    session_id, link = _up(linked_app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"),
                           permission("per_1", "ses_a"))  # fmt: skip
    client, auth = TestClient(linked_app), _auth(linked_app)
    shown = client.get(f"/v1/sessions/{session_id}", headers=auth).json()["pending"]
    assert shown["request_id"] == "per_1"
    # Answered at the terminal meanwhile, and the next one came up: "Always allow" must not land on it.
    link.on_event(Event("permission.replied", {"sessionID": "ses_a", "requestID": "per_1", "reply": "once"}))
    server.permissions = [{**PERMISSION, "id": "per_2"}]
    link.on_event(permission("per_2", "ses_a"))
    wrong = client.post(
        f"/v1/sessions/{session_id}/approve", headers=auth, json={"option": "always", "expected": "per_1"}
    )
    assert wrong.status_code == 409
    assert client.post(f"/v1/sessions/{session_id}/deny", headers=auth, json={"expected": "per_1"}).status_code == 409
    assert server.posts() == []
    right = client.post(
        f"/v1/sessions/{session_id}/approve", headers=auth, json={"option": "always", "expected": "per_2"}
    )
    assert right.status_code == 200
    assert server.posts() == [("/permission/per_2/reply", {"reply": "always"})]
    server.permissions = [{**PERMISSION, "id": "per_3"}]
    link.on_event(permission("per_3", "ses_a"))
    older = client.post(f"/v1/sessions/{session_id}/deny", headers=auth)  # an app before `expected`: as before
    assert older.status_code == 200
    assert server.posts()[-1] == ("/permission/per_3/reply", {"reply": "reject"})


def test_expected_on_a_screen_prompt_without_an_id_changes_nothing(
    make_app: Callable[..., FastAPI], tmux: FakeTmux
) -> None:
    app = make_app()
    sid, _ = _pane(app, tmux, "")
    app.state.directory._expecting(sid, "per_9")  # no request id to compare: answered as before (no Conflict)


def test_stop_goes_through_the_route_to_the_server_s_abort(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    session_id, link = _up(linked_app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"))
    client, auth = TestClient(linked_app), _auth(linked_app)
    assert linked_app.state.sessions.runtime_of(linked_app.state.sessions.repo.get(session_id)).config.interrupt == []
    assert client.get(f"/v1/sessions/{session_id}", headers=auth).json()["capabilities"]["interrupt"]
    answer = client.post(f"/v1/sessions/{session_id}/interrupt", headers=auth)
    assert (answer.status_code, answer.json()["state"]) == (200, "busy")
    assert server.posts() == [("/session/ses_a/abort", None)]
    link._set(link.state.DOWN)  # unlinked, and no TOML steps: no Stop
    assert not client.get(f"/v1/sessions/{session_id}", headers=auth).json()["capabilities"]["interrupt"]
    assert client.post(f"/v1/sessions/{session_id}/interrupt", headers=auth).status_code == 409


def test_a_hub_sends_the_request_it_saw_to_the_node(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.test_nodes import nodes

    _, source, _ = nodes(tmp_path)
    asked: list[tuple[str, str, dict[str, Any] | None]] = []
    sent = {"session_id": "mac~a1", "state": "busy", "option": "always"}
    monkeypatch.setattr(source, "_call", lambda sid, method, params=None: asked.append((sid, method, params)) or sent)
    source.approve("mac~a1", "always", None, "per_2")
    source.deny("mac~a1", "per_2")
    source.deny("mac~a1")  # nothing to compare: as a hub before it sent
    assert asked == [
        ("mac~a1", "approve", {"option": "always", "expected": "per_2"}),
        ("mac~a1", "deny", {"expected": "per_2"}),
        ("mac~a1", "deny", None),
    ]


def test_a_node_whose_request_is_another_answers_409(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    from muxtower.errors import Conflict
    from muxtower.nodes.api import NodeApi

    session_id, _ = _up(linked_app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"),
                        permission("per_1", "ses_a"))  # fmt: skip
    api = NodeApi(linked_app.state.directory, None, None, None, linked_app.state.audit, None)  # type: ignore[arg-type]
    with pytest.raises(Conflict):
        api.handle("approve", {"session_id": session_id, "option": "always", "expected": "per_0"})
    with pytest.raises(Conflict):
        api.handle("deny", {"session_id": session_id, "expected": "per_0"})
    assert server.posts() == []


def test_a_linked_pane_is_never_called_remote_control(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    from muxtower.mcp.describe import reached

    session_id, _ = _up(linked_app, tmux, tmp_path, created("ses_a"))
    session = linked_app.state.directory.get(session_id)
    assert session.remote_id == "ses_a" and session.capabilities.remote_control is False
    assert not session.capabilities.linked_thread
    line = reached(session, "hub")
    assert "Remote Control" not in line and line.endswith("'s server")
    bound = session.model_copy(
        update={"capabilities": session.capabilities.model_copy(update={"remote_control": True})}
    )
    assert reached(bound, "hub").endswith(", also Remote Control")
    older = session.model_copy(
        update={"capabilities": session.capabilities.model_copy(update={"remote_control": None})}
    )
    assert reached(older, "hub").endswith(", also Remote Control")  # a node before the field: as it said then


# --- before its first message ----------------------------------------------------------------------------------------


def test_a_fresh_pane_offers_an_empty_conversation_that_fills_in_live(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    """OpenCode makes its session only at the first message: until then the view is offered, empty (200, no
    items), and the first message typed into the TUI makes the session the link hears of, sent on as news."""
    session_id, link = _up(linked_app, tmux, tmp_path)  # linked, no session of OpenCode's yet
    linker = linked_app.state.sessions.linker
    published: list[tuple[str, Any]] = []
    linker.news = lambda topic, news: published.append((topic, news))
    directory = linked_app.state.directory
    view = directory.get(session_id)
    assert view.capabilities.conversation and view.remote_id is None
    client = TestClient(linked_app)
    res = client.get(f"/v1/sessions/{session_id}/conversation", headers=_auth(linked_app))
    assert res.status_code == 200 and res.json()["items"] == [] and res.json()["latest_seq"] == 0
    from muxtower.terminal.models import SendInput

    directory.send_input(session_id, SendInput(text="Plan the launch"))
    assert _linked_pane(tmux, session_id).sent  # typed into its TUI, which starts the session
    link.on_event(created("ses_a"))
    link.on_event(Event("message.updated", {"info": user("m1")}))
    link.on_event(Event("message.part.updated", {"part": part("p1", "m1", "text", text="Plan the launch")}))
    assert published and published[-1][0] == f"conversation:{session_id}"
    assert published[-1][1].thread == "ses_a"
    assert [i.text for i in published[-1][1].items] == ["Plan the launch"]
    said = directory.conversation(session_id, 0, 50)
    assert said.thread == "ses_a" and [i.text for i in said.items] == ["Plan the launch"]


def test_a_pane_waiting_for_its_server_offers_it_and_one_that_never_listened_does_not(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    from muxtower.sessions import linking
    from muxtower.sessions.models import CreateSession

    linker = linked_app.state.sessions.linker
    waiting: list[Callable[[], None]] = []
    monkeypatch.setattr(linker, "_run", lambda step, name: waiting.append(step))
    made = linked_app.state.sessions.create(CreateSession(runtime="linked", cwd=str(tmp_path), name="Plan the launch"))
    directory = linked_app.state.directory
    assert directory.get(made.id).capabilities.conversation  # its server not listening yet: offered already
    assert directory.conversation(made.id, 0, 50).items == []
    monkeypatch.setattr(linking, "wait_for_listener", lambda *args, **kwargs: None)
    waiting.pop()()  # it never listened
    assert not directory.get(made.id).capabilities.conversation  # its screen only, as before
    res = TestClient(linked_app).get(f"/v1/sessions/{made.id}/conversation", headers=_auth(linked_app))
    assert res.status_code == 409 and res.json()["detail"] == "No conversation yet"


def test_read_session_shows_the_screen_of_a_pane_with_no_conversation_yet(
    linked_app: FastAPI, tmux: FakeTmux, tmp_path: Path, server: Server
) -> None:
    """Its conversation is offered from launch, empty: an agent stuck on its start screen (a sign-in error, a model
    picker) is read off its screen, not as an empty conversation."""
    from muxtower.mcp.service import McpTools, ReadArgs

    session_id, link = _up(linked_app, tmux, tmp_path)
    _linked_pane(tmux, session_id).screen = "Provider sign-in failed: check your key\n"
    tools = McpTools(linked_app.state.directory, None, None, "hub")  # type: ignore[arg-type]
    said = tools.read_session(ReadArgs(session_id=session_id))
    assert "Screen:" in said and "Provider sign-in failed" in said and "Recent conversation:" not in said
    link.on_event(created("ses_a"))
    link.on_event(Event("message.updated", {"info": user("m1")}))
    link.on_event(Event("message.part.updated", {"part": part("p1", "m1", "text", text="Plan the launch")}))
    said = tools.read_session(ReadArgs(session_id=session_id))
    assert "Recent conversation:" in said and "Plan the launch" in said
