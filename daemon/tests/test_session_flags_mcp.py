"""set_session_flags is the concierge's alone, as the Inbox's tools are: listed to it and callable by it,
absent from every other session's tools/list (which stays as it was: test_inbox_mcp.py) and refused to them.
It sets the same marks the app does, and list_sessions shows them. Made-up data only."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.fakes import FakeTmux
from tests.test_inbox_mcp import _call, _hub, _rpc, _text

pytestmark = pytest.mark.usefixtures("signed_in")  # the concierge on its automatic runtime: one signed in


def _names(client: TestClient, token: str) -> set[str]:
    return {t["name"] for t in _rpc(client, token, "tools/list").json()["result"]["tools"]}


def test_only_the_concierge_lists_and_calls_it(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    app, concierge, worker, worker_id = _hub(make_app, tmp_path, tmux)
    client = TestClient(app)
    _, phone = app.state.tokens.create("phone")
    for token in (worker, phone):
        assert "set_session_flags" not in _names(client, token)
        assert b"set_session_flags" not in _rpc(client, token, "tools/list").content
        refused = _call(client, token, "set_session_flags", session_id=worker_id, pinned=True)
        assert refused["error"]["code"] == -32602 and "unknown tool" in refused["error"]["message"]

    [tool] = [t for t in _rpc(client, concierge, "tools/list").json()["result"]["tools"]
              if t["name"] == "set_session_flags"]  # fmt: skip
    assert len(tool["description"]) <= 300
    assert set(tool["inputSchema"]["properties"]) == {"session_id", "read", "pinned", "hidden"}


def test_it_sets_the_marks_list_sessions_shows(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    app, concierge, _, worker_id = _hub(make_app, tmp_path, tmux)
    client = TestClient(app)

    def row() -> str:
        listed = _text(_call(client, concierge, "list_sessions", all=True))
        return next(line for line in listed.splitlines() if line.startswith(worker_id))

    assert not {"unread", "pinned", "hidden"} & set(row().split(" · ")[-2].split())
    said = _text(_call(client, concierge, "set_session_flags", session_id=worker_id, read=False, pinned=True))
    assert said == "worker: unread, pinned."
    assert {"unread", "pinned"} <= set(row().split())
    _call(client, concierge, "set_session_flags", session_id=worker_id, hidden=True)
    assert "hidden" in row().split()
    assert worker_id not in _text(_call(client, concierge, "list_sessions"))  # hidden: out of the default list
    said = _text(_call(client, concierge, "set_session_flags", session_id=worker_id, read=True, pinned=False,
                       hidden=False))  # fmt: skip
    assert said == "worker: read, not pinned, not hidden."
    assert not {"unread", "pinned", "hidden"} & set(row().split())

    nothing = _call(client, concierge, "set_session_flags", session_id=worker_id)
    assert nothing["result"]["isError"]
    unknown = _call(client, concierge, "set_session_flags", session_id="nope", pinned=True)
    assert unknown["result"]["isError"]
    session = json.loads(client.get(f"/v1/sessions/{worker_id}", headers={
        "Authorization": f"Bearer {app.state.tokens.create('tablet')[1]}"}).content)  # fmt: skip
    assert session["pinned"] is False and session["hidden"] is False


def test_on_a_node_no_session_sees_it(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> None:
    app, concierge, _, worker_id = _hub(make_app, tmp_path, tmux)
    client = TestClient(app)
    app.state.mcp.is_node = lambda: True
    assert "set_session_flags" not in _names(client, concierge)
    assert _call(client, concierge, "set_session_flags", session_id=worker_id, pinned=True)["error"]["code"] == -32602
