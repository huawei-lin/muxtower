from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.recovery.idle import empty_prompt
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.models import CreateSession, Session
from muxtower.terminal.stream import SessionsFrame
from tests.fakes import FakeTmux
from tests.screens import AGY_BUSY, AGY_READY, CODEX_IDLE, IDLE_BOX, OPENCODE_IDLE
from tests.test_recovery import AGENT


def test_check_the_editor_not_just_the_hook() -> None:
    runtimes = load_runtimes(None)
    agent = runtimes["antigravity"]
    assert empty_prompt(agent, AGY_READY, (2, 0))
    history = "previous output\tcolumn\n"
    assert empty_prompt(agent, history + AGY_READY + " status\tinfo", (2, 1))
    assert not empty_prompt(agent, history + AGY_READY.replace(">", "> \t"), (2, 1))
    hint = "\x1b[94m>\x1b[39m \x1b[90mAuto mode: edits & safe commands auto-approved (shift+tab to cycle)\x1b[39m"
    assert empty_prompt(agent, AGY_READY.replace(">", hint), (2, 0))
    assert not empty_prompt(agent, AGY_BUSY, (2, 1))
    assert not empty_prompt(agent, AGY_READY + "\n> draft", (5, 3))
    assert empty_prompt(runtimes["claude-code"], IDLE_BOX, None)
    codex = CODEX_IDLE.replace("Ask Codex to do anything", "")
    assert empty_prompt(runtimes["codex"], codex, (2, 0))
    editor = OPENCODE_IDLE[: OPENCODE_IDLE.index("  ┃  Build")].count("\n") - 2
    assert empty_prompt(runtimes["opencode"], OPENCODE_IDLE, (4, editor))
    for draft in (
        '"draft";',
        "/model",
        "“中文” µ∆√…· 👩‍💻",
        "a" * 2100,
        "one\ntwo",
        "\t\r\ntext",
        "\x1b[200~hi\x1b[201~",
    ):
        assert not empty_prompt(runtimes["codex"], codex.replace("› ", "› " + draft), (2, 0))
        edited = OPENCODE_IDLE.replace("  ┃\n  ┃\n", "  ┃\n  ┃  " + draft + "\n")
        assert not empty_prompt(runtimes["opencode"], edited, (4, editor))
        assert not empty_prompt(agent, AGY_READY.replace(">", "> " + draft), (2, 0))
        assert not empty_prompt(runtimes["claude-code"], IDLE_BOX.replace("❯ ", "❯ " + draft), None)


def test_sleep_survives_restart_and_only_send_resumes(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    def make() -> FastAPI:
        app = make_app(sessions={"sleep_after_hours": 24}, recovery={"mode": "auto"})
        monkeypatch.setattr(app.state.directory, "interrupted_transcript", lambda sid: str(tmp_path / "trace"))
        return app

    app = make()
    service = app.state.sessions
    made = service.create(CreateSession(runtime="claude-code", cwd=str(tmp_path)))
    sid = made.id
    rec = service.record(sid)
    pane = tmux.pane(rec.pane)
    pane.screen = IDLE_BOX
    app.state.monitor.tick()
    rec = service.record(sid)
    rec.agent_id = AGENT
    service.repo.upsert(rec)
    idle = app.state.idle_sessions
    now = datetime.now(UTC)
    assert not idle.sleep(sid, now + timedelta(hours=23))
    later = now + timedelta(hours=25)
    pane.screen = IDLE_BOX.replace("❯ ", "❯ 未发送")
    assert not idle.sleep(sid, later)
    pane.screen = IDLE_BOX
    with app.state.directory.input_lock(sid):
        assert not idle.sleep(sid, later)
    assert idle.sleep(sid, later)
    assert not tmux.panes
    app = make()
    assert app.state.recovery.check() == 0 and not tmux.panes
    listed = app.state.directory.get(sid)
    assert listed.sleeping and not listed.archived_at and listed.capabilities.conversation
    assert not app.state.recovery.interrupted()
    client = TestClient(app)
    _, token = app.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {token}"}
    assert client.get("/v1/recovery", headers=auth).json()["sessions"] == []
    # Older tabs build their restart banner from interrupted_at alone on list and stream updates.
    (row,) = client.get("/v1/sessions", headers=auth).json()
    assert row["sleeping"] and row["interrupted_at"] is None and row["listing"] == "listed"
    old_report = dict(row, interrupted_at=now.isoformat())
    sleeping = Session.model_validate(old_report)
    interrupted = Session.model_validate(dict(old_report, id="actually-interrupted", sleeping=False))
    frame = SessionsFrame(sessions=[sleeping] * 70 + [interrupted]).model_dump(mode="json")
    assert [s["id"] for s in frame["sessions"] if s["interrupted_at"]] == ["actually-interrupted"]
    assert app.state.sessions.record(sid).interrupted_at is not None
    url = f"/v1/sessions/{sid}/input"
    assert client.post(url, headers=auth, json={"key": "Enter"}).status_code == 409
    assert not tmux.panes
    with monkeypatch.context() as missing:
        missing.setattr(app.state.directory, "interrupted_transcript", lambda sid: None)
        failed = client.post(url, headers=auth, json={"text": "keep this", "enter": True})
        assert failed.status_code == 409 and not tmux.panes
        assert app.state.sessions.record(sid).sleeping
    start = tmux.new_session

    def start_ready(*args: object, **kwargs: object):
        ref = start(*args, **kwargs)
        tmux.pane(ref).screen = IDLE_BOX
        return ref

    monkeypatch.setattr(tmux, "new_session", start_ready)
    res = client.post(url, headers=auth, json={"text": "hello", "enter": True})
    assert res.status_code == 204, res.text
    new = app.state.sessions.record(sid)
    assert not new.sleeping and not new.interrupted_at and new.agent_id == AGENT
    assert tmux.pane(new.pane).sent == [("text", "hello"), ("key", "Enter")]


def test_node_sleeps_locally_and_only_its_hub_message_wakes_it(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    import json

    from muxtower.nodes.api import NodeApi
    from muxtower.nodes.link import NodeLink
    from muxtower.nodes.protocol import PROTOCOL, Hello
    from muxtower.terminal.models import SendInput

    node = make_app(state_dir=tmp_path / "node", sessions={"sleep_after_hours": 24})
    owner = make_app(state_dir=tmp_path / "hub")
    service = node.state.sessions
    sid = service.create(CreateSession(runtime="claude-code", cwd=str(tmp_path))).id
    record = service.record(sid)
    record.agent_id = AGENT
    service.repo.upsert(record)
    tmux.pane(record.pane).screen = IDLE_BOX
    node.state.monitor.tick()
    monkeypatch.setattr(node.state.directory, "interrupted_transcript", lambda sid: str(tmp_path / "trace"))
    until = datetime.now(UTC) + timedelta(days=2)
    node.state.monitor.add_viewer(sid, 0)
    assert not node.state.idle_sessions.sleep(sid, until)
    node.state.monitor.remove_viewer(sid, 0)
    assert node.state.idle_sessions.sleep(sid, until)
    api = NodeApi(node.state.directory, None, None, None, node.state.audit, None)  # type: ignore[arg-type]
    hub = owner.state.nodes
    name, _ = hub.claim("worker")
    hub.on_event(name, "sessions", api.sessions())
    start = tmux.new_session

    def start_ready(*args: object, **kwargs: object):
        ref = start(*args, **kwargs)
        tmux.pane(ref).screen = IDLE_BOX
        return ref

    monkeypatch.setattr(tmux, "new_session", start_ready)

    async def run() -> None:
        async def send(frame: str) -> None:
            request = json.loads(frame)
            result = await asyncio.to_thread(api.handle, request["method"], request["params"])
            link.answered({"id": request["id"], "result": result})

        async def hangup(_: int) -> None:
            pass

        link = NodeLink(name, send, hangup)
        hub.take(name, link, Hello(protocol=PROTOCOL, oldest=1, name=name, version="1"))
        remote_id = f"{name}~{sid}"
        directory = owner.state.directory
        assert directory.get(remote_id).sleeping and not tmux.panes
        assert directory.get(remote_id).interrupted_at is None
        assert not await asyncio.to_thread(directory.send_or_hold, remote_id, SendInput(text="from hub", enter=True))
        assert tmux.pane(service.record(sid).pane).sent == [("text", "from hub"), ("key", "Enter")]
        hub.on_event(name, "sessions", api.sessions())
        assert not directory.get(remote_id).sleeping

    asyncio.run(run())
