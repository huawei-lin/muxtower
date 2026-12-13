"""POST /v1/sessions/{id}/interrupt: a source's own way (`Interruptible`), else the runtime's TOML `interrupt`
steps (no default in code); idempotent when nothing runs; a node's through the link's `interrupt` (protocol 6),
which an older link does not offer."""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.nodes.api import NodeApi
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import METHODS, OLDEST, PROTOCOL, Hello, agree, supports
from muxtower.runtimes.models import AgentState
from muxtower.sources.codex.ports import Message
from muxtower.sources.remote_control.service import RemoteControlSource
from tests import screens
from tests.fakes import FakeTmux
from tests.rc_fakes import FakeRemoteControl, session
from tests.test_codex_source import THREAD, FakeAppServer, _client
from tests.test_mcp import _rpc


def _auth(app: FastAPI) -> dict[str, str]:
    _, token = app.state.tokens.create("phone")
    return {"Authorization": f"Bearer {token}"}


def _pane(app: FastAPI, tmux: FakeTmux, screen: str) -> tuple[str, Any]:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screen
    app.state.monitor.tick()
    [listed] = app.state.directory.list()
    return listed.id, pane


def test_a_working_pane_is_sent_its_runtimes_steps_and_an_idle_one_nothing(
    make_app: Callable[..., FastAPI], tmux: FakeTmux
) -> None:
    app = make_app()
    sid, pane = _pane(app, tmux, screens.BUSY)
    client, auth = TestClient(app), _auth(app)
    assert app.state.directory.get(sid).capabilities.interrupt
    answer = client.post(f"/v1/sessions/{sid}/interrupt", headers=auth)
    assert answer.status_code == 200 and answer.json() == {"session_id": sid, "state": "busy"}
    assert pane.sent == [("key", "Escape")]
    pane.screen = screens.IDLE
    app.state.monitor.tick()
    again = client.post(f"/v1/sessions/{sid}/interrupt", headers=auth)
    assert again.status_code == 200 and again.json()["state"] == "idle"
    assert pane.sent == [("key", "Escape")]  # nothing ran: nothing sent


def test_a_runtime_without_steps_cannot_be_interrupted(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    runtimes = tmp_path / "config" / "runtimes"
    runtimes.mkdir(parents=True)
    (runtimes / "claude-code.toml").write_text('name = "claude-code"\nbinary = "claude"\ninterrupt = []\n')
    app = make_app()
    sid, pane = _pane(app, tmux, screens.BUSY)
    assert not app.state.directory.get(sid).capabilities.interrupt
    answer = TestClient(app).post(f"/v1/sessions/{sid}/interrupt", headers=_auth(app))
    assert answer.status_code == 409 and pane.sent == []


def test_the_mcp_tool_interrupts_through_the_same_path(make_app: Callable[..., FastAPI], tmux: FakeTmux) -> None:
    app = make_app()
    sid, pane = _pane(app, tmux, screens.BUSY)
    called = _rpc(TestClient(app), _auth(app), "tools/call", {"name": "interrupt", "arguments": {"session_id": sid}})
    assert "interrupted" in json.dumps(called["result"]) and pane.sent == [("key", "Escape")]


def test_a_headless_codex_turn_is_interrupted_in_codex_and_an_idle_thread_left(tmp_path: Path) -> None:
    server = FakeAppServer()
    client, source, auth = _client(tmp_path, server)
    client.post("/v1/sessions", headers=auth, json={"runtime": "codex", "cwd": str(tmp_path), "headless": True})
    assert client.post(f"/v1/sessions/{THREAD}/interrupt", headers=auth).json()["state"] == "idle"
    assert not any(method == "turn/interrupt" for method, _ in server.calls)
    source.apply(Message("turn/started", {"threadId": THREAD, "turn": {"id": "t1"}}))
    source.apply(
        Message("thread/status/changed", {"threadId": THREAD, "status": {"type": "active", "activeFlags": []}})
    )
    assert client.get(f"/v1/sessions/{THREAD}", headers=auth).json()["capabilities"]["interrupt"]
    client.post(f"/v1/sessions/{THREAD}/interrupt", headers=auth)
    assert server.calls[-1] == ("turn/interrupt", {"threadId": THREAD, "turnId": "t1"})


def test_a_remote_control_session_is_interrupted_there_only_while_it_works() -> None:
    port = FakeRemoteControl()
    source = RemoteControlSource(port, {"env_box": "build-box"})
    port.sessions = [session("cse_1")]
    source.tick()
    assert source.interrupt("cse_1") == AgentState.IDLE and port.calls == []
    port.sessions = [session("cse_1", worker_status="running")]
    source.tick()
    assert source.get("cse_1").capabilities.interrupt
    assert source.interrupt("cse_1") == AgentState.BUSY and port.calls == [("interrupt", "cse_1")]


def _node_and_hub(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> tuple[FastAPI, NodeApi, Any, FastAPI, str]:
    node = make_app(state_dir=tmp_path / "node")
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.BUSY
    node.state.monitor.tick()
    api = NodeApi(node.state.directory, None, None, None, node.state.audit, None)  # type: ignore[arg-type]
    hub = make_app(state_dir=tmp_path / "hub")
    name, _ = hub.state.nodes.claim("build-box")
    return node, api, pane, hub, name


def _link(hub: FastAPI, api: NodeApi, name: str, asked: list[str], protocol: int) -> NodeLink:
    async def send(frame: str) -> None:
        request = json.loads(frame)
        asked.append(request["method"])
        result = await asyncio.to_thread(api.handle, request["method"], request["params"])
        link.answered({"id": request["id"], "result": result})

    async def hangup(_: int) -> None:
        pass

    link = NodeLink(name, send, hangup)
    hub.state.nodes.take(name, link, Hello(protocol=protocol, oldest=OLDEST, name=name, version="1"))
    hub.state.nodes.on_event(name, "sessions", api.sessions())
    return link


def test_a_nodes_session_is_interrupted_by_its_node(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    _, api, pane, hub, name = _node_and_hub(make_app, tmux, tmp_path)
    asked: list[str] = []

    async def run() -> None:
        _link(hub, api, name, asked, PROTOCOL)
        [listed] = hub.state.directory.list()
        assert listed.node == name and listed.capabilities.interrupt
        state = await asyncio.to_thread(hub.state.directory.interrupt, listed.id)
        assert state == AgentState.BUSY and asked == ["interrupt"] and pane.sent == [("key", "Escape")]

    asyncio.run(run())


def test_a_node_whose_link_is_older_is_interrupted_with_escape_as_a_key(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    node, api, pane, hub, name = _node_and_hub(make_app, tmux, tmp_path)
    asked: list[str] = []

    async def run() -> None:
        link = _link(hub, api, name, asked, PROTOCOL - 1)
        assert link.protocol_version == PROTOCOL - 1
        [listed] = hub.state.directory.list()
        assert listed.capabilities.interrupt and listed.capabilities.screen  # as the app inferred before
        client, auth = TestClient(hub), _auth(hub)
        answer = await asyncio.to_thread(client.post, f"/v1/sessions/{listed.id}/interrupt", headers=auth)
        assert answer.status_code == 200 and answer.json()["state"] == "busy"
        assert asked == ["input"] and pane.sent == [("key", "Escape")]  # never the method it does not know
        pane.screen = screens.IDLE
        node.state.monitor.tick()
        hub.state.nodes.on_event(name, "sessions", api.sessions())
        answer = await asyncio.to_thread(client.post, f"/v1/sessions/{listed.id}/interrupt", headers=auth)
        assert answer.json()["state"] == "idle" and asked == ["input"]  # idle: nothing sent

    asyncio.run(run())


def test_the_method_raises_the_protocol_and_an_older_peer_still_links() -> None:
    assert "interrupt" in METHODS and PROTOCOL == 6
    assert not supports(5, "interrupt") and supports(PROTOCOL, "interrupt")
    assert agree(5, OLDEST) == 5  # an older hub or node: the link speaks its protocol, no update asked
    assert OLDEST == 1


def test_an_older_nodes_screen_session_without_the_field_is_offered_it_as_before(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    _, api, _, hub, name = _node_and_hub(make_app, tmux, tmp_path)
    sent = api.sessions()
    for s in sent:
        s["capabilities"].pop("interrupt")  # a node from before the field
    asked: list[str] = []

    async def run() -> None:
        _link(hub, api, name, asked, 5)
        hub.state.nodes.on_event(name, "sessions", sent)
        [listed] = hub.state.directory.list()
        assert listed.capabilities.interrupt  # a screen session, as the app inferred

    asyncio.run(run())


def test_a_session_waiting_on_the_owner_is_not_sent_anything(make_app: Callable[..., FastAPI], tmux: FakeTmux) -> None:
    app = make_app()
    sid, pane = _pane(app, tmux, screens.PERMISSION)
    assert app.state.directory.get(sid).state == AgentState.NEEDS_PERMISSION
    answer = TestClient(app).post(f"/v1/sessions/{sid}/interrupt", headers=_auth(app))
    assert answer.json()["state"] == "needs_permission" and pane.sent == []  # Escape would deny it
    port = FakeRemoteControl()
    source = RemoteControlSource(port, {"env_box": "build-box"})
    port.sessions = [session("cse_1", worker_status="requires_action")]
    source.tick()
    assert source.interrupt("cse_1") == AgentState.NEEDS_PERMISSION and port.calls == []
