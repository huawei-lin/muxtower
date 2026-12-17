"""Stdio-to-Streamable-HTTP MCP bridge for harnesses that configure MCP servers globally (Antigravity CLI).

Antigravity loads MCP servers from `~/.gemini/config/mcp_config.json` rather than a per-session CLI flag.
Muxtower registers this bridge once under `"muxtower"` and passes each launched session's own endpoint and
session token via `MUXTOWER_MCP_URL` and `MUXTOWER_MCP_TOKEN` in the pane's environment.

- Inside a muxtower-launched session: every JSON-RPC 2.0 line on stdin is forwarded as an HTTP POST to
  `MUXTOWER_MCP_URL` with `Authorization: Bearer <MUXTOWER_MCP_TOKEN>` (bypassing any system HTTP proxy so
  localhost traffic is never hijacked), and JSON responses are written back to stdout one line per message.
- Outside muxtower (env vars unset): answers `initialize`, `ping`, and `tools/list` (empty list) locally and
  returns `-32601` for unknown methods so standalone `agy` sessions start cleanly with zero extra tools.

Standard library only so it starts in milliseconds under `python -I -S`."""

import http.client
import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

MCP_URL_ENV = "MUXTOWER_MCP_URL"
MCP_TOKEN_ENV = "MUXTOWER_MCP_TOKEN"  # noqa: S105 - env var name, not a secret
CONNECT_RETRIES = (0.2, 0.5, 1.0)
REQUEST_TIMEOUT = 120.0
BRIDGE = Path(__file__)


def bridge_command() -> tuple[str, list[str]]:
    """Executable and argv to run this bridge with the daemon's Python (isolated, stdlib only)."""
    return sys.executable, ["-I", "-S", str(BRIDGE)]


def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _inactive_reply(msg: Any) -> dict[str, Any] | None:
    """Minimal MCP responses when `agy` runs outside muxtower (no session MCP env set)."""
    if not isinstance(msg, dict) or "id" not in msg:
        return None
    msg_id, method = msg["id"], msg.get("method")
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "muxtower", "version": "0"},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": []}}
    return _error(msg_id, -32601, f"method not found: {method}")


def forward(url: str, token: str, payload: bytes) -> tuple[int, bytes]:
    """POST `payload` directly to the daemon's `/v1/mcp` endpoint without using HTTP_PROXY."""
    parsed = urlsplit(url)
    host = parsed.hostname or "127.0.0.1"
    use_https = parsed.scheme == "https"
    port = parsed.port or (443 if use_https else 80)
    target = parsed.path or "/"
    if parsed.query:
        target = f"{target}?{parsed.query}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Connection": "close",
    }
    for wait in (*CONNECT_RETRIES, None):
        conn: http.client.HTTPConnection = (
            http.client.HTTPSConnection(host, port, timeout=REQUEST_TIMEOUT)
            if use_https
            else http.client.HTTPConnection(host, port, timeout=REQUEST_TIMEOUT)
        )
        try:
            conn.request("POST", target, body=payload, headers=headers)
            resp = conn.getresponse()
            body = resp.read()
            return resp.status, body
        except ConnectionRefusedError:
            if wait is None:
                raise
            time.sleep(wait)
        finally:
            conn.close()
    raise ConnectionRefusedError("muxtower daemon unreachable")


def handle_line(raw: bytes, url: str | None, token: str | None) -> str | None:
    """Process one newline-delimited JSON-RPC frame; return a single-line JSON reply or None."""
    stripped = raw.strip()
    if not stripped:
        return None
    try:
        msg: Any = json.loads(stripped)
    except ValueError:
        return json.dumps(_error(None, -32700, "parse error"), separators=(",", ":"))
    if not url or not token:
        reply = _inactive_reply(msg)
        return json.dumps(reply, separators=(",", ":"), ensure_ascii=False) if reply is not None else None
    has_id = isinstance(msg, dict) and "id" in msg
    msg_id = msg["id"] if has_id else None
    try:
        status, body = forward(url, token, stripped)
    except OSError as exc:
        if not has_id:
            return None
        return json.dumps(_error(msg_id, -32000, f"muxtower daemon unreachable: {exc}"), separators=(",", ":"))
    if status == 202 or not body.strip():
        return None
    if 200 <= status < 300:
        try:
            parsed_body = json.loads(body)
        except ValueError:
            return body.decode("utf-8", errors="replace").replace("\r", "").replace("\n", " ")
        return json.dumps(parsed_body, separators=(",", ":"), ensure_ascii=False)
    if not has_id:
        return None
    detail = body.decode("utf-8", errors="replace").strip()[:200] or f"HTTP {status}"
    return json.dumps(_error(msg_id, -32000, f"muxtower MCP error ({status}): {detail}"), separators=(",", ":"))


def main() -> None:
    url = os.environ.get(MCP_URL_ENV) or None
    token = os.environ.get(MCP_TOKEN_ENV) or None
    for raw in sys.stdin.buffer:
        reply = handle_line(raw, url, token)
        if reply is not None:
            sys.stdout.write(reply + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
