"""`Session.context` and `GET /v1/sessions/{id}/usage`: read from a pane's transcript here, from its node for a
node's session (the link's `session_usage`, protocol 7; an older node's: 404, and no context), nothing for a
runtime that reads no usage."""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.nodes.api import NodeApi
from muxtower.nodes.protocol import METHODS, PROTOCOL, supports
from tests import screens
from tests.fakes import FakeTmux
from tests.test_interrupt import _auth, _link
from tests.test_tokens import assistant, write

MODEL = "claude-opus-5-5"  # a shipped entry: its window and prices come from the shipped TOML


def _session_with_transcript(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> tuple[str, Path]:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.IDLE
    app.state.monitor.tick()
    [listed] = app.state.directory.list()
    log = tmp_path / f"{listed.id}.jsonl"
    lines = [json.loads(assistant("msg_a", "2026-12-10T10:00:00Z", 10, 300_000, 60_000, 5))]
    lines[0]["message"]["model"] = MODEL
    write(log, *(json.dumps(line) for line in lines))
    app.state.sessions.live_of(listed.id).hook_transcript = str(log)
    app.state.monitor.tick()
    app.state.token_usage.service.poll()
    return listed.id, log


def test_a_panes_card_shows_its_context_and_the_detail_its_usage(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    sid, _ = _session_with_transcript(app, tmux, tmp_path)
    client, auth = TestClient(app), _auth(app)
    [card] = [s for s in client.get("/v1/sessions", headers=auth).json() if s["id"] == sid]
    assert card["context"]["tokens"] == 360_010
    assert card["context"]["threshold"] == 400_000 and card["context"]["threshold_source"] == "model_default"
    assert card["context"]["window"] == 1_000_000 and card["context"]["model"] == MODEL
    assert card["context"]["stale"] is False
    answer = client.get(f"/v1/sessions/{sid}/usage", params={"tz": "UTC"}, headers=auth)
    assert answer.status_code == 200
    usage = answer.json()
    assert usage["headroom"] == 400_000 - 360_010 and usage["model"] == MODEL and usage["zone"] == "UTC"
    assert usage["lifetime"]["responses"] == 1 and usage["lifetime"]["cost_usd"] is not None
    # Claude Code records no cost of its own: the estimate alone, for every response.
    assert usage["recorded_by"] is None and usage["lifetime"]["recorded_cost_usd"] is None
    assert usage["lifetime"]["estimated_cost_usd"] == usage["lifetime"]["cost_usd"]
    assert usage["rewrites"]["count"] == 0  # 60k written, but under half of its 360k input
    assert usage["rewrites"]["rule"] == {"min_tokens": 50_000, "min_share": 0.5, "provisional": True}
    assert usage["coverage"]["logs"] == 1 and usage["coverage"]["subagents_counted"] is False
    assert len(usage["days"]) == 7
    assert client.get(f"/v1/sessions/{sid}/usage", params={"tz": "Nowhere/Else"}, headers=auth).status_code == 400


def test_a_runtime_that_reads_no_usage_shows_nothing(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    runtimes = tmp_path / "config" / "runtimes"
    runtimes.mkdir(parents=True)
    (runtimes / "claude-code.toml").write_text(
        'replace = true\nname = "claude-code"\nbinary = "claude"\n[usage]\nreader = "nope"\n'
    )
    app = make_app()
    sid, _ = _session_with_transcript(app, tmux, tmp_path)
    client, auth = TestClient(app), _auth(app)
    assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["context"] is None
    assert client.get(f"/v1/sessions/{sid}/usage", headers=auth).status_code == 404


def _hub_and_node(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> tuple[FastAPI, NodeApi, str]:
    node = make_app(state_dir=tmp_path / "node")
    _session_with_transcript(node, tmux, tmp_path)
    api = NodeApi(node.state.directory, None, None, None, node.state.audit, None)  # type: ignore[arg-type]
    hub = make_app(state_dir=tmp_path / "hub")
    name, _ = hub.state.nodes.claim("build-box")
    return hub, api, name


def test_a_nodes_session_is_read_on_its_node(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> None:
    hub, api, name = _hub_and_node(make_app, tmux, tmp_path)
    asked: list[str] = []

    async def run() -> None:
        _link(hub, api, name, asked, PROTOCOL)
        [listed] = hub.state.directory.list()
        assert listed.node == name and listed.context is not None and listed.context.tokens == 360_010
        client, auth = TestClient(hub), _auth(hub)
        answer: Any = await asyncio.to_thread(client.get, f"/v1/sessions/{listed.id}/usage", headers=auth)
        assert answer.status_code == 200 and asked == ["session_usage"]
        assert answer.json()["session_id"] == listed.id and answer.json()["lifetime"]["responses"] == 1

    asyncio.run(run())


def test_an_older_node_reads_none(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> None:
    hub, api, name = _hub_and_node(make_app, tmux, tmp_path)
    asked: list[str] = []

    async def run() -> None:
        _link(hub, api, name, asked, 6)
        [listed] = hub.state.directory.list()
        client, auth = TestClient(hub), _auth(hub)
        answer: Any = await asyncio.to_thread(client.get, f"/v1/sessions/{listed.id}/usage", headers=auth)
        assert answer.status_code == 404 and asked == []  # never asked a method it does not know

    asyncio.run(run())


def test_the_method_raises_the_protocol() -> None:
    assert "session_usage" in METHODS and PROTOCOL >= 7
    assert not supports(6, "session_usage") and supports(7, "session_usage")


def test_what_was_counted_stays_with_an_archived_session(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    sid, _ = _session_with_transcript(app, tmux, tmp_path)
    store = app.state.token_usage.service.store
    assert app.state.archiver.archive(sid)  # archiving closes its pane after it keeps the copy: the rows stay
    assert sid in store.sessions()
    assert TestClient(app).get(f"/v1/sessions/{sid}/usage", headers=_auth(app)).json()["lifetime"]["responses"] == 1


def test_what_was_counted_goes_with_a_session_forgotten_without_a_copy(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    sid, _ = _session_with_transcript(app, tmux, tmp_path)
    store = app.state.token_usage.service.store
    app.state.sessions.forget(sid)  # recovery off, or its pane lost: no archived copy
    assert sid not in store.sessions()
