"""Ordinary sessions can add one open Todo in their own project, including over the team link."""

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.errors import Invalid, Unavailable
from muxtower.inbox.models import TEXT_CHARS
from muxtower.nodes import asked
from muxtower.sessions.models import CreateSession
from tests.fakes import FakeTmux
from tests.test_inbox_mcp import INBOX_TOOLS, _call, _hub, _rpc, _text


def _worker(app: FastAPI, tmux: FakeTmux, cwd: Path) -> tuple[str, str]:
    worker = app.state.sessions.create(CreateSession(runtime="codex", cwd=str(cwd), name="worker"))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == worker.tmux_session)
    return worker.id, pane.env["MUXTOWER_MCP_TOKEN"]


def test_add_todo_without_a_concierge(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    assert app.state.concierge.session_id is None
    sid, token = _worker(app, tmux, tmp_path)
    client = TestClient(app)
    tools = {t["name"]: t for t in _rpc(client, token, "tools/list").json()["result"]["tools"]}
    assert not tools.keys() & INBOX_TOOLS
    assert "owner asks" in tools["add_todo"]["description"]
    schema = tools["add_todo"]["inputSchema"]
    assert list(schema["properties"]) == schema["required"] == ["text"]
    assert schema["additionalProperties"] is False

    app.state.teams.set_project(sid, "acme/shop")
    reply = _call(client, token, "add_todo", text="  Plan the launch  ")
    [item] = app.state.inbox.inbox().items
    assert _text(reply) == f"Added Todo #{item.id} in acme/shop."
    assert (item.text, item.project, item.status) == ("Plan the launch", "acme/shop", "open")
    assert item.due is item.due_target is item.handed is None
    assert not app.state.team_tasks.repo.held()
    assert app.state.audit.ever("mcp:add_todo")
    assert app.state.audit.ever("inbox-add")


@pytest.mark.usefixtures("signed_in")
def test_only_ordinary_sessions_list_and_call_add_todo(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    app, concierge, worker, sid = _hub(make_app, tmp_path, tmux)
    client = TestClient(app)
    assert "add_todo" not in app.state.sessions.muxtower_tools()
    for token in (concierge, app.state.tokens.create(f"session {sid}")[1], app.state.tokens.extra[CLI_TOKEN_NAME]):
        assert b"add_todo" not in _rpc(client, token, "tools/list").content
        assert "unknown tool" in _call(client, token, "add_todo", text="x")["error"]["message"]
    assert _rpc(client, worker + "x", "tools/call", {"name": "add_todo", "arguments": {"text": "x"}}).status_code == 401
    for name in INBOX_TOOLS:
        assert "unknown tool" in _call(client, worker, name)["error"]["message"]
    assert not app.state.inbox.inbox().items


def test_bad_or_extra_arguments_never_write(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    _, token = _worker(app, tmux, tmp_path)
    client = TestClient(app)
    for extra in ("project", "session_id", "owner", "due", "on_due", "due_target", "id", "status", "role"):
        reply = _call(client, token, "add_todo", text="x", **{extra: "other"})
        assert reply["error"]["code"] == -32602
    for text in ("", 123, None, "x" * (TEXT_CHARS + 1)):
        assert _call(client, token, "add_todo", text=text)["error"]["code"] == -32602
    assert _call(client, token, "add_todo", text=" \n ")["result"]["isError"]
    assert not app.state.inbox.inbox().items


def test_no_write_without_an_active_session_and_project(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    sid, token = _worker(app, tmux, tmp_path)
    client = TestClient(app)
    member = app.state.teams.find(sid)
    ended = member.session.model_copy(update={"archived_at": member.session.created_at})
    for invalid in (replace(member, project="?"), replace(member, session=ended)):
        app.state.teams.find = lambda _sid, result=invalid: result
        assert _call(client, token, "add_todo", text="x")["result"]["isError"]
    assert not app.state.inbox.inbox().items


async def test_hub_checks_node_calls(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    sid, _ = _worker(app, tmux, tmp_path)
    for params, status in (
        ({"owner": True}, 400),
        ({"owner": True, "session_id": sid}, 400),
        ({"session_id": sid}, 404),  # a hub session is never the node's
        ({"session_id": "other~worker"}, 404),
        ({"session_id": sid, "arguments": {"text": "x", "project": "other"}}, 400),
    ):
        call = {"tool": "add_todo", "arguments": {"text": "x"}, **params}
        frame = {"id": 1, "method": "team_tool", "params": call}
        reply = json.loads(await asked.answer(app.state.mcp, "build-box", frame))
        assert reply["error"]["status"] == status
    assert not app.state.inbox.inbox().items


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (Invalid("no team tool 'add_todo' here"), "update the hub"),
        (Unavailable("timeout"), "before retrying"),
    ],
)
def test_no_local_fallback_on_hub_errors(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, error: Exception, message: str
) -> None:
    _, token = _worker(app, tmux, tmp_path)

    def fail(*args: Any) -> None:
        raise error

    app.state.hub.ask = fail
    reply = _call(TestClient(app), token, "add_todo", text="x")
    assert reply["result"]["isError"] and message in _text(reply)
    assert not app.state.inbox.inbox().items
