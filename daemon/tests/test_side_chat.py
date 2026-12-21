"""A side question uses its session's local fork, never its terminal."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict, Unavailable
from muxtower.sessions.models import Conversation, ConversationItem, ConversationItemKind, CreateSession
from muxtower.side_chat.models import AskSideChat
from tests.fakes import FakeTmux


@pytest.fixture
def active(app: FastAPI, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str, Mock]:
    local = app.state.sessions
    session = local.create(CreateSession(runtime="codex", cwd=str(tmp_path), name="Plan the launch"))
    sid = session.id
    home = tmp_path / "login"
    home.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(home))
    (home / "auth.json").write_text('{"OPENAI_API_KEY":"fixture"}')
    record = replace(local.record(sid), launch_home=str(home), agent_id=str(uuid4()))
    local.repo.upsert(record)
    path = home / f"rollout-{record.agent_id}.jsonl"
    path.write_text("{}\n")
    local.live_of(sid).transcript = str(path)
    runner = Mock(return_value="Answer")
    app.state.side_chat.runner.ask = runner
    key = local.get(sid).capabilities.side_chat
    assert key
    return sid, key, runner


def test_http(
    active: tuple[str, str, Mock], app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    sid, key, ask = active
    url = f"/v1/sessions/{sid}/side-chat?thread={key}"
    pane = next(iter(tmux.panes.values()))
    pane.screen = "private screen"
    assert client.get(url).status_code == 401
    assert client.post(url, json={"question": "hello"}).status_code == 401
    assert not ask.called
    assert client.post(url, headers=auth, json={"question": "   "}).status_code == 400
    assert client.post(url, headers=auth, json={"question": "First question", "quote": "quote"}).status_code == 200
    assert ask.call_args.args[2] == app.state.sessions.record(sid).agent_id
    assert "private screen" not in ask.call_args.args[3]
    assert client.post(url, headers=auth, json={"question": "Second question"}).status_code == 200
    assert "First question" in ask.call_args.args[3]
    assert len(client.get(url, headers=auth).json()["messages"]) == 4
    assert client.delete(url, headers=auth).status_code == 204
    assert client.post(url, headers=auth, json={"question": "Fresh"}).status_code == 200
    assert "First question" not in ask.call_args.args[3]
    assert not pane.sent
    local = app.state.sessions
    local.repo.upsert(replace(local.record(sid), agent_id=str(uuid4())))
    assert client.get(url, headers=auth).status_code == 409
    assert client.post(url, headers=auth, json={"question": "Old"}).status_code == 409
    assert ask.call_count == 3


def test_explicit_excerpt(active: tuple[str, str, Mock], app: FastAPI) -> None:
    sid, key, ask = active
    service = app.state.side_chat
    service.directory.conversation = Mock(
        return_value=Conversation(
            session_id=sid,
            latest_seq=1,
            items=[ConversationItem(seq=1, kind=ConversationItemKind.REPLY, text="public reply")],
        )
    )
    ask.side_effect = Unavailable("failed")
    with pytest.raises(Unavailable):
        service.ask(sid, key, AskSideChat(question="Side question"))
    assert ask.call_count == 1 and not service.directory.conversation.called
    assert service.thread(sid, key).pending is None
    ask.side_effect = None
    service.ask(sid, key, AskSideChat(question="Side question", excerpt=True))
    assert ask.call_count == 2 and ask.call_args.args[2] is None
    assert "public reply" in ask.call_args.args[3]


def test_in_flight_and_stale(active: tuple[str, str, Mock], app: FastAPI) -> None:
    sid, key, ask = active
    service = app.state.side_chat
    body = AskSideChat(question="First")

    def during(*args: object) -> str:
        assert service.thread(sid, key).pending == body
        with pytest.raises(Conflict):
            service.clear(sid, key)
        with pytest.raises(Conflict):
            service.ask(sid, key, body)
        local = app.state.sessions
        local.repo.upsert(replace(local.record(sid), agent_id=str(uuid4())))
        return "stale"

    ask.side_effect = during
    with pytest.raises(Conflict):
        service.ask(sid, key, body)
    assert service.store.list(sid, key) == []


def test_node_only(active: tuple[str, str, Mock], app: FastAPI) -> None:
    sid, key, ask = active
    service = app.state.side_chat
    session = service.directory.local.get(sid)
    service.directory.get = Mock(return_value=session.model_copy(update={"node": "worker"}))
    service.remote = Mock(side_effect=Conflict("offline"))
    with pytest.raises(Conflict):
        service.ask(sid, key, AskSideChat(question="test"))
    assert not ask.called
    service.remote = service.local
    assert service.ask(sid, key, AskSideChat(question="test")).assistant_message.content == "Answer"
    assert ask.call_count == 1


def test_wrong_home_or_thread(
    active: tuple[str, str, Mock], app: FastAPI, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    sid, key, ask = active
    service = app.state.side_chat
    body = AskSideChat(question="Where?")
    local = app.state.sessions
    local.live_of(sid).transcript = str(tmp_path / f"rollout-{local.record(sid).agent_id}.jsonl")
    Path(local.live_of(sid).transcript).write_text("{}")
    with pytest.raises(Conflict):
        service.ask(sid, key, body)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    with pytest.raises(Conflict):
        service.ask(sid, key, body)
    assert not ask.called


def test_history_cap(active: tuple[str, str, Mock], app: FastAPI) -> None:
    sid, key, ask = active
    service = app.state.side_chat
    for i in range(21):
        service.ask(sid, key, AskSideChat(question=f"Turn {i}."))
    assert len(service.thread(sid, key).messages) == 40
    assert "Turn 0." not in ask.call_args.args[3]
    assert "Turn 19." in ask.call_args.args[3]
