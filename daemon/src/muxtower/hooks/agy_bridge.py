"""Opt-in command hook and stdio MCP bridge for Antigravity CLI.

Installed by path: python -I -S agy_bridge.py hook|mcp. Keep this copy's contract stable. Only
the launch environment supplies credentials and endpoints. Hooks report state, never decisions.
"""

import http.client
import json
import os
import re
import sys
from typing import Any

HARNESS = "agy-events"
HOOK_PATH = f"/v1/hooks/{HARNESS}"
MCP_PATH = "/v1/mcp"
HOOK_URL_ENV = "MUXTOWER_AGY_HOOK_URL"
MCP_URL_ENV = "MUXTOWER_AGY_MCP_URL"
HOOK_SESSION_ENV = "MUXTOWER_AGY_HOOK_SESSION"
MCP_SESSION_ENV = "MUXTOWER_AGY_MCP_SESSION"
MAX_FRAME = 4 * 1024 * 1024
MAX_REPLY = 16 * 1024 * 1024
EVENTS = ("SessionStart", "PreInvocation", "PostInvocation", "PreToolUse", "PostToolUse", "Stop")


def port(url: str, path: str) -> int | None:
    """Only the daemon's exact loopback endpoint. No DNS, proxy, redirects or URL credentials."""
    match = re.fullmatch(r"http://(?:127\.0\.0\.1|localhost):([0-9]{1,5})(/.*)", url)
    if match and match[2] == path and 0 < (number := int(match[1])) <= 65535:
        return number
    return None


def legacy_port(sid: str) -> int | None:
    """Pre-upgrade panes supplied one loopback MCP URL and a matching pair of session tokens.
    The old target filename is only a marker. Never open a file named by the environment.
    """
    if any(key in os.environ for key in (HOOK_SESSION_ENV, MCP_SESSION_ENV, HOOK_URL_ENV, MCP_URL_ENV)):
        return None
    target = os.environ.get("MUXTOWER_HOOK_TARGET", "")
    if not target.endswith(f"/{sid}.antigravity.json"):
        return None
    token = os.environ.get("MUXTOWER_HOOK_TOKEN")
    if not token or os.environ.get("MUXTOWER_MCP_TOKEN") != f"session.{sid}.{token}":
        return None
    return port(os.environ.get("MUXTOWER_MCP_URL", ""), MCP_PATH)


def post(path: str, payload: bytes) -> bytes | None:
    hook = path == HOOK_PATH
    number = port(os.environ.get(HOOK_URL_ENV if hook else MCP_URL_ENV, ""), path)
    sid = os.environ.get("MUXTOWER_SESSION_ID", "")
    if not re.fullmatch("[0-9a-f]{12}", sid):
        return None
    # An inherited endpoint from another pane must never receive this pane's credentials.
    if number is None:
        number = legacy_port(sid)
        if number is None:
            return None
    elif sid != os.environ.get(HOOK_SESSION_ENV if hook else MCP_SESSION_ENV):
        return None
    token = os.environ.get("MUXTOWER_HOOK_TOKEN" if hook else "MUXTOWER_MCP_TOKEN", "")
    prefix = "" if hook else f"session.{sid}."
    if not token.startswith(prefix) or not re.fullmatch("[a-zA-Z0-9_-]+", token.removeprefix(prefix)):
        return None
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    if hook:
        headers["X-Muxtower-Session"] = sid
    conn = http.client.HTTPConnection("127.0.0.1", number, timeout=2 if hook else 120)
    try:
        conn.request("POST", path, body=payload, headers=headers)
        response = conn.getresponse()
        if response.status != 200 or hook:
            return b""
        reply = response.read(MAX_REPLY + 1)
        return reply if len(reply) <= MAX_REPLY else b""
    finally:
        conn.close()


def report(raw: bytes) -> dict[str, object]:
    """Keep state markers and a bounded conversation hint. Child activity cannot end or revive the parent turn."""
    if len(raw) > MAX_FRAME:
        raise ValueError("oversized event")
    body = json.loads(raw)
    if not isinstance(body, dict) or body.get("hookEventName") not in EVENTS:
        raise ValueError("unknown event")
    root = body.get("rootConversationId")
    if root not in (None, "") and (not isinstance(root, str) or root != body.get("conversationId")):
        raise ValueError("not a root event")
    event: dict[str, object] = {"hookEventName": body["hookEventName"]}
    cid, path = body.get("conversationId"), body.get("transcriptPath")
    if (
        isinstance(cid, str)
        and re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", cid)
        and isinstance(path, str)
        and 0 < len(path) <= 4096
        and path.isprintable()
    ):
        event.update(conversationId=cid, transcriptPath=path)
    if body["hookEventName"] == "Stop":
        if "fullyIdle" in body and not isinstance(body["fullyIdle"], bool):
            raise ValueError("invalid idle flag")
        reason = body.get("terminationReason")
        if reason in ("ERROR", "USER_CANCELED"):
            event["terminationReason"] = reason
        if body.get("fullyIdle") is False:
            event["fullyIdle"] = False
    return event


def hook() -> None:
    try:
        if os.environ.get(HOOK_URL_ENV) or legacy_port(os.environ.get("MUXTOWER_SESSION_ID", "")):
            post(HOOK_PATH, json.dumps(report(sys.stdin.buffer.read(MAX_FRAME + 1))).encode())
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        pass  # Fail open for the CLI, without logging payloads or transport details.
    print("{}")


def error(msg_id: object, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def inactive(msg: dict[str, Any]) -> dict[str, Any]:
    """Ordinary launches still get a working handshake, with no tools."""
    method = msg["method"]
    result: dict[str, Any] = {}
    if method == "initialize":
        result = {
            "protocolVersion": "2025-03-26",
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "muxtower", "version": "0"},
        }
    elif method == "tools/list":
        result = {"tools": []}
    elif method != "ping":
        return error(msg["id"], -32601, "method not found")
    return {"jsonrpc": "2.0", "id": msg["id"], "result": result}


def handle_line(raw: bytes) -> dict[str, Any] | None:
    try:
        msg = json.loads(raw)
    except (ValueError, RecursionError):
        return error(None, -32700, "parse error")
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return error(None, -32600, "invalid request")
    if "id" not in msg:
        return None  # The daemon ignores notifications.
    msg_id = msg["id"]
    if type(msg_id) not in (int, str):
        return error(None, -32600, "invalid request")
    try:
        body = post(MCP_PATH, raw)
        if body is None:
            return inactive(msg)
        reply = json.loads(body)
        if isinstance(reply, dict) and reply.get("jsonrpc") == "2.0" and reply.get("id") == msg_id:
            return reply
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        pass
    return error(msg_id, -32000, "MCP request failed")


def mcp() -> None:
    stream = sys.stdin.buffer
    reply: dict[str, Any] | None
    while raw := stream.readline(MAX_FRAME + 1):
        if len(raw) > MAX_FRAME:
            while raw and not raw.endswith(b"\n"):
                raw = stream.readline(MAX_FRAME + 1)
            reply = error(None, -32600, "request too large")
        elif not raw.strip():
            continue
        else:
            reply = handle_line(raw)
        if reply is not None:
            print(json.dumps(reply, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["hook"]:
        hook()
    elif sys.argv[1:] == ["mcp"]:
        mcp()
