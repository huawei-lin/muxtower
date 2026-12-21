from pathlib import Path
from typing import Any

import pytest

from muxtower.errors import Conflict, NotFound
from muxtower.sources.codex.ports import Message
from tests.test_codex_shared import DESKTOP, TUI, FakeShared, _client, thread


@pytest.mark.parametrize("relation", [{"attachedToThreadId": TUI}, {"threadSource": "tui_side_chat"}])
def test_hidden_before_resume(tmp_path: Path, relation: dict[str, str]) -> None:
    server = FakeShared()
    server.loaded[DESKTOP] = thread(DESKTOP, forkedFromId=TUI, parentThreadId=None, **relation)
    server.loaded[TUI]["forkedFromId"] = DESKTOP  # Ordinary independent fork.
    client, source, auth = _client(tmp_path, server)
    assert source._connect() and source.refresh()
    source.apply(Message("item/commandExecution/requestApproval", {"threadId": DESKTOP, "command": "check"}, 4))
    assert [s["id"] for s in client.get("/v1/sessions", headers=auth).json()] == [TUI]
    for suffix in ("", "/conversation"):
        assert client.get(f"/v1/sessions/{DESKTOP}{suffix}", headers=auth).status_code == 404
    with pytest.raises(NotFound):
        source.send_text(DESKTOP, "test")
    with pytest.raises(NotFound):
        source.interrupt(DESKTOP)
    assert [m for m, p in server.calls if p.get("threadId") == DESKTOP] == ["thread/read"]
    assert ("thread/read", {"threadId": DESKTOP, "includeTurns": False}) in server.calls
    assert not server.responses


def test_resume_recheck(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeShared()
    _, source, _ = _client(tmp_path, server)
    request = server.request

    def changed(method: str, params: dict[str, Any]) -> dict[str, Any]:
        if method == "thread/resume" and params["threadId"] == DESKTOP:
            server.loaded[DESKTOP]["attachedToThreadId"] = TUI
        return request(method, params)

    monkeypatch.setattr(server, "request", changed)
    assert source._connect() and source.refresh()
    assert not source.owns(DESKTOP)
    assert ("thread/unsubscribe", {"threadId": DESKTOP}) in server.calls


@pytest.mark.parametrize("phase", ["thread/read", "thread/resume"])
def test_incomplete_metadata_retries_without_retaining_a_subscription(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    server = FakeShared()
    _, source, _ = _client(tmp_path, server)
    request = server.request

    def incomplete(method: str, params: dict[str, Any]) -> dict[str, Any]:
        result = request(method, params)
        if method == phase and params["threadId"] == DESKTOP:
            result["thread"].pop("source")
        return result

    monkeypatch.setattr(server, "request", incomplete)
    assert source._connect() and source.refresh()
    assert not source.owns(DESKTOP)
    methods = [m for m, p in server.calls if p.get("threadId") == DESKTOP]
    assert methods == (["thread/read"] if phase == "thread/read" else ["thread/read", phase, "thread/unsubscribe"])
    monkeypatch.setattr(server, "request", request)
    source.apply(Message("thread/started", {"threadId": DESKTOP}))
    assert source.refresh() and source.owns(DESKTOP)


@pytest.mark.parametrize("unsupported", [False, True])
def test_older_shared_server_never_subscribes_blindly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unsupported: bool
) -> None:
    server = FakeShared()
    _, source, _ = _client(tmp_path, server)
    request = server.request

    def older(method: str, params: dict[str, Any]) -> dict[str, Any]:
        result = request(method, params)
        if method == "thread/read" and params["threadId"] == DESKTOP:
            if unsupported:
                raise Conflict("unknown method")
            result["thread"].pop("ephemeral")
        return result

    monkeypatch.setattr(server, "request", older)
    assert source._connect() and source.refresh()
    assert source.owns(TUI) and not source.owns(DESKTOP)
    assert [m for m, p in server.calls if p.get("threadId") == DESKTOP] == ["thread/read"]
    monkeypatch.setattr(server, "request", request)
    source.apply(Message("thread/started", {"threadId": DESKTOP}))
    assert source.refresh() and source.owns(DESKTOP)
