"""A side question uses its session's local fork, never its terminal."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict, Unavailable
from muxtower.sessions.models import Conversation, ConversationItem, ConversationItemKind, CreateSession
from muxtower.sessions.ports import SessionSource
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
    assert ask.call_args.args[4] == app.state.sessions.record(sid).cwd  # where it reads the project's files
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


def test_an_agent_that_cannot_fork_is_given_the_recent_messages(
    app: FastAPI, tmp_path: Path, client: TestClient, auth: dict[str, str]
) -> None:
    local = app.state.sessions
    sid = local.create(CreateSession(runtime="antigravity", cwd=str(tmp_path), name="Plan")).id
    assert local.get(sid).capabilities.side_chat  # even before its conversation is known
    local.repo.upsert(replace(local.record(sid), agent_id=str(uuid4())))
    key = local.get(sid).capabilities.side_chat
    assert key and local.record(sid).launch_home is None
    ask = Mock(return_value="Answer")
    app.state.side_chat.runner.ask = ask
    reply = ConversationItem(seq=1, kind=ConversationItemKind.REPLY, text="public reply")
    app.state.side_chat.directory.conversation = Mock(
        return_value=Conversation(session_id=sid, latest_seq=1, items=[reply])
    )
    url = f"/v1/sessions/{sid}/side-chat?thread={key}"
    assert client.post(url, headers=auth, json={"question": "Why?"}).status_code == 200
    assert ask.call_args.args[1:3] == (None, None) and "public reply" in ask.call_args.args[3]
    app.state.side_chat.directory.conversation.return_value = Conversation(session_id=sid, latest_seq=0, items=[])
    assert client.post(url, headers=auth, json={"question": "And before anything is said?"}).status_code == 200


def test_a_remote_control_id_is_not_another_thread(
    app: FastAPI, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Claude Code on Remote Control has a remote id of its own, unlike a thread of a shared server."""
    local = app.state.sessions
    sid = local.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="Plan")).id
    home = tmp_path / "login"
    home.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    record = replace(local.record(sid), launch_home=str(home), agent_id=str(uuid4()))
    local.repo.upsert(record)
    path = home / "projects" / "p" / f"{record.agent_id}.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("{}\n")
    local.live_of(sid).transcript = str(path)
    local.accounts.check = Mock()
    service = app.state.side_chat
    service.runner.ask = Mock(return_value="Answer")
    shown = local.get(sid)
    key = shown.capabilities.side_chat
    assert key
    service.directory.get = Mock(return_value=shown.model_copy(update={"remote_id": "cse_01ABC"}))
    assert service.ask(sid, key, AskSideChat(question="Where?")).assistant_message.content == "Answer"
    assert service.runner.ask.call_args.args[2] == record.agent_id


@pytest.mark.parametrize("change", [{"source": SessionSource.ADOPTED, "launch_home": None}, {"agent_id": None}])
def test_a_session_that_cannot_be_forked_is_asked_about_with_what_it_shows(
    active: tuple[str, str, Mock], app: FastAPI, tmux: FakeTmux, change: dict[str, Any]
) -> None:
    """One muxtower did not launch, or whose conversation is not known, has side chat too."""
    sid, _, ask = active
    local = app.state.sessions
    local.repo.upsert(replace(local.record(sid), **change))
    local.live_of(sid).transcript = None
    next(iter(tmux.panes.values())).screen = "\x1b[32mthe pane says\x1b[0m"
    service = app.state.side_chat
    service.directory.conversation = Mock(return_value=Conversation(session_id=sid, latest_seq=0, items=[]))
    key = local.get(sid).capabilities.side_chat
    assert key
    assert service.ask(sid, key, AskSideChat(question="What now?")).assistant_message.content == "Answer"
    assert ask.call_args.args[2] is None
    assert "the pane says" in ask.call_args.args[3] and "\x1b" not in ask.call_args.args[3]
    local.repo.upsert(replace(local.record(sid), interrupted_at=datetime.now(UTC)))
    assert local.get(sid).capabilities.side_chat is None


def test_history_from_before_threads_stays_with_its_session(active: tuple[str, str, Mock], app: FastAPI) -> None:
    sid, key, _ = active
    service = app.state.side_chat
    with service.store.db.transaction() as conn:
        conn.execute(
            "INSERT INTO side_chat_messages (id, session_id, thread, role, content, created_at) "
            "VALUES ('old', ?, '', 'user', 'asked before', '2026-12-01T00:00:00+00:00')",
            (sid,),
        )
    service.ask(sid, key, AskSideChat(question="And now?"))
    assert [m.content for m in service.thread(sid, key).messages] == ["asked before", "And now?", "Answer"]
    service.clear(sid, key)
    assert service.thread(sid, key).messages == []
