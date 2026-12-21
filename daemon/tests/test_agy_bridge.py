"""The installed stdlib adapter with synthetic launch environments and a fake HTTP transport."""

import http.client
import io
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from muxtower.hooks import agy_bridge as bridge
from muxtower.hooks import agy_event, agy_install
from muxtower.hooks.ports import HOOK_TOKEN_ENV, MCP_TOKEN_ENV

SID = "0123456789ab"
BASE = "http://127.0.0.1:8123"
LIST = b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}'


@pytest.fixture
def transport(monkeypatch: pytest.MonkeyPatch) -> Mock:
    for key, value in {
        "MUXTOWER_SESSION_ID": SID,
        bridge.HOOK_SESSION_ENV: SID,
        bridge.MCP_SESSION_ENV: SID,
        HOOK_TOKEN_ENV: "test-hook",
        MCP_TOKEN_ENV: f"session.{SID}.test-mcp",
        bridge.HOOK_URL_ENV: BASE + bridge.HOOK_PATH,
        bridge.MCP_URL_ENV: BASE + bridge.MCP_PATH,
    }.items():
        monkeypatch.setenv(key, value)
    conn = Mock()
    monkeypatch.setattr(http.client, "HTTPConnection", conn)
    return conn


def test_standalone_copy_is_inert(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    agy_install.configure("mcp", False, tmp_path)
    copy = tmp_path / "hooks" / "agy_bridge.py"

    def run(mode: str, payload: bytes) -> bytes:
        done = subprocess.run(  # noqa: S603 - isolated installed copy, no session environment
            [sys.executable, "-I", "-S", str(copy), mode],
            input=payload,
            capture_output=True,
            env={"HOME": str(tmp_path)},
            check=True,
        )
        assert not done.stderr
        return done.stdout

    assert run("hook", b'{"hookEventName":"PreToolUse"}') == b"{}\n"
    replies = run("mcp", b'{"jsonrpc":"2.0","id":0,"method":"initialize"}\n' + LIST + b"\n")
    init, tools = map(json.loads, replies.splitlines())
    assert init["result"]["serverInfo"]["name"] == "muxtower"
    assert tools["result"] == {"tools": []}


def test_hook_only_reports_state(
    transport: Mock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert bridge.EVENTS == agy_event.EVENTS
    body = {
        "hookEventName": "PreToolUse",
        "toolCall": {"args": {"private": True}},
        "transcriptPath": "/untrusted",
        "session": "other",
        "url": "https://example.com",
        "token": "untrusted",
    }
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(body).encode())))
    bridge.hook()
    assert capsys.readouterr() == ("{}\n", "")
    transport.assert_called_once_with("127.0.0.1", 8123, timeout=2)
    call = transport.return_value.request.call_args
    assert call.args == ("POST", bridge.HOOK_PATH)
    assert json.loads(call.kwargs["body"]) == {"hookEventName": "PreToolUse"}
    assert call.kwargs["headers"]["Authorization"] == "Bearer test-hook"
    assert call.kwargs["headers"]["X-Muxtower-Session"] == SID


def test_hook_never_decides_or_logs(
    transport: Mock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    transport.return_value.request.side_effect = ConnectionRefusedError("private")
    for raw in (
        b"{",
        b'{"hookEventName":"Stop","rootConversationId":"parent","conversationId":"child"}',
        b'{"hookEventName":"Stop","terminationReason":"ERROR"}',
    ):
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
        bridge.hook()
        assert capsys.readouterr() == ("{}\n", "")
    assert transport.call_count == 1


def test_mcp_forwarding(transport: Mock) -> None:
    reply = {"jsonrpc": "2.0", "id": 1, "result": {"tools": [{"name": "example"}]}}
    response = transport.return_value.getresponse.return_value
    response.status = 200
    response.read.return_value = json.dumps(reply, indent=2).encode()
    assert bridge.handle_line(LIST) == reply
    transport.assert_called_once_with("127.0.0.1", 8123, timeout=120)
    call = transport.return_value.request.call_args
    assert call.args == ("POST", "/v1/mcp")
    assert call.kwargs["headers"]["Authorization"] == f"Bearer session.{SID}.test-mcp"
    assert call.kwargs["body"] == LIST
    assert bridge.handle_line(b'{"jsonrpc":"2.0","method":"notifications/initialized"}') is None
    assert transport.call_count == 1


def test_mcp_errors_hide_details_and_do_not_retry(transport: Mock) -> None:
    response = transport.return_value.getresponse.return_value
    response.read.return_value = b"private"
    for status in (200, 302, 401, 500):
        response.status = status
        reply = bridge.handle_line(LIST)
        assert reply and reply["id"] == 1 and reply["error"]["code"] == -32000
        assert "private" not in str(reply)
    assert transport.call_count == 4


@pytest.mark.parametrize(
    "url", ["https://example.com/v1/mcp", BASE + "/v1/mcp?to=other", BASE + "/v1/hooks/agy-events"]
)
def test_reject_other_destinations(transport: Mock, monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv(bridge.MCP_URL_ENV, url)
    reply = bridge.handle_line(LIST)
    assert reply and reply["result"]["tools"] == []
    transport.assert_not_called()


@pytest.mark.parametrize("token", ["device", "session.other.sample", f"session.{SID}.x\r\nother: value"])
def test_only_current_session_token(transport: Mock, monkeypatch: pytest.MonkeyPatch, token: str) -> None:
    monkeypatch.setenv(MCP_TOKEN_ENV, token)
    bridge.handle_line(LIST)
    transport.assert_not_called()


def test_inherited_endpoints_are_inert(transport: Mock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(bridge.HOOK_SESSION_ENV, "other")
    monkeypatch.setenv(bridge.MCP_SESSION_ENV, "other")
    assert bridge.post(bridge.HOOK_PATH, b"{}") is None
    assert bridge.post(bridge.MCP_PATH, LIST) is None
    transport.assert_not_called()


def test_oversized_line_does_not_become_a_tool_call(
    transport: Mock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(bridge, "MAX_FRAME", 64)
    monkeypatch.delenv(bridge.MCP_URL_ENV)
    frames = b"x" * 65 + LIST + b"\n" + LIST + b"\n"
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(frames)))
    bridge.mcp()
    bad, good = map(json.loads, capsys.readouterr().out.splitlines())
    assert bad["error"]["code"] == -32600
    assert good["result"] == {"tools": []}
    transport.assert_not_called()


def test_legacy_pair_only(transport: Mock, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in (bridge.HOOK_SESSION_ENV, bridge.MCP_SESSION_ENV, bridge.HOOK_URL_ENV, bridge.MCP_URL_ENV):
        monkeypatch.delenv(key)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("MUXTOWER_HOOK_TARGET", str(tmp_path / f"{SID}.antigravity.json"))
    monkeypatch.setenv("MUXTOWER_MCP_URL", BASE + bridge.MCP_PATH)
    monkeypatch.setenv(MCP_TOKEN_ENV, f"session.{SID}.test-hook")
    bridge.post(bridge.HOOK_PATH, b"{}")
    transport.assert_called_once_with("127.0.0.1", 8123, timeout=2)
    transport.reset_mock()
    transport.return_value.getresponse.return_value.status = 400
    bridge.post(bridge.MCP_PATH, LIST)
    transport.assert_called_once_with("127.0.0.1", 8123, timeout=120)
    transport.reset_mock()
    for key, value in [
        (bridge.HOOK_SESSION_ENV, "other"),
        (bridge.MCP_URL_ENV, BASE + bridge.MCP_PATH),
        ("MUXTOWER_MCP_URL", "http://example.org:8123/v1/mcp"),
        ("MUXTOWER_HOOK_TARGET", str(tmp_path / "other.antigravity.json")),
        (MCP_TOKEN_ENV, "session.other.test-hook"),
        (HOOK_TOKEN_ENV, "other"),
    ]:
        with monkeypatch.context() as scoped:
            scoped.setenv(key, value)
            bridge.post(bridge.HOOK_PATH, b"{}")
            bridge.post(bridge.MCP_PATH, LIST)
            transport.assert_not_called()
