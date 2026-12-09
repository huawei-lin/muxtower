"""Antigravity CLI hooks, relay, transcript reader, and screen classification tests."""

import io
import json
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.agents.antigravity import AntigravityTranscript
from muxtower.hooks import relay
from muxtower.hooks.antigravity import (
    FLAT_EVENTS,
    HOOK_KEY,
    HOOK_TARGET_ENV,
    MATCHER_EVENTS,
    AntigravityHooks,
    ensure_global_hooks,
)
from muxtower.hooks.ports import HookLaunch
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.interrupted import agent_id_of
from muxtower.sessions.models import ConversationItemKind
from muxtower.sessions.transcripts import builder_for
from muxtower.writes.tracker import written_paths
from tests.fakes import FakeTmux


def test_ensure_global_hooks_preserves_existing_user_hooks(tmp_path: Path) -> None:
    hooks_file = tmp_path / "hooks.json"
    hooks_file.write_text(
        json.dumps({"my-linter": {"PostToolUse": [{"matcher": "write_file", "hooks": [{"command": "lint"}]}]}}),
        encoding="utf-8",
    )
    ensure_global_hooks("python3 relay.py --env MUXTOWER_HOOK_TARGET --antigravity", hooks_file)
    data = json.loads(hooks_file.read_text(encoding="utf-8"))
    assert "my-linter" in data
    entry = data[HOOK_KEY]
    for event in FLAT_EVENTS:
        assert entry[event][0]["type"] == "command"
        assert "relay.py" in entry[event][0]["command"]
    for event in MATCHER_EVENTS:
        assert entry[event][0]["matcher"] == "*"
        assert entry[event][0]["hooks"][0]["type"] == "command"


def test_launch_writes_private_target_and_returns_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    launch = HookLaunch("s1", "secret", "http://127.0.0.1:8731/v1/hooks/antigravity", tmp_path / "hooks")
    harness = AntigravityHooks()
    assert harness.launch_args(launch) == []
    env = harness.launch_env(launch)
    target = tmp_path / "hooks" / "s1.antigravity.json"
    assert env == {HOOK_TARGET_ENV: str(target)}
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert json.loads(target.read_text())["token"] == "secret"
    global_hooks = tmp_path / ".gemini" / "config" / "hooks.json"
    assert HOOK_KEY in json.loads(global_hooks.read_text())


def test_relay_antigravity_posts_and_outputs_pass_through_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    got: list[tuple[str, dict[str, str], bytes]] = []

    class Hooks(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            body = self.rfile.read(int(self.headers["Content-Length"]))
            got.append((self.path, dict(self.headers), body))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Hooks)
    threading.Thread(target=server.handle_request, daemon=True).start()
    target = tmp_path / "t.json"
    url = f"http://127.0.0.1:{server.server_port}/v1/hooks/antigravity"
    target.write_text(json.dumps({"url": url, "session": "s1", "token": "secret"}))

    event = json.dumps(
        {
            "hookEventName": "PreToolUse",
            "toolCall": {"id": "c1", "name": "run_command", "args": {"CommandLine": "pytest"}},
        }
    ).encode()
    monkeypatch.setenv(HOOK_TARGET_ENV, str(target))
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(event)))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    relay.main(["relay.py", "--env", HOOK_TARGET_ENV, "--antigravity"])
    server.server_close()

    assert got[0][0] == "/v1/hooks/antigravity"
    assert got[0][2] == event
    assert json.loads(out.getvalue()) == {"decision": "allow"}

    # Unset env var (ordinary agy session outside muxtower): no POST, still valid JSON.
    monkeypatch.delenv(HOOK_TARGET_ENV, raising=False)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b'{"hookEventName": "SessionStart"}')))
    out2 = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out2)
    relay.main(["relay.py", "--env", HOOK_TARGET_ENV, "--antigravity"])
    assert json.loads(out2.getvalue()) == {}


def test_launched_antigravity_reports_state_and_questions(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    res = client.post("/v1/sessions", json={"runtime": "antigravity", "cwd": str(tmp_path)}, headers=auth)
    assert res.status_code == 201, res.text
    session_id = res.json()["id"]
    pane = next(iter(tmux.panes.values()))
    assert pane.argv[0] == "agy"
    assert HOOK_TARGET_ENV in pane.env
    target = json.loads((app.state.sessions.hook_files / f"{session_id}.antigravity.json").read_text())
    headers = {"Authorization": f"Bearer {target['token']}", "X-Muxtower-Session": session_id}

    transcript = str(
        tmp_path
        / ".gemini"
        / "antigravity-cli"
        / "brain"
        / "ec33ebf9-0cba-4100-8142-c61503f6c587"
        / ".system_generated"
        / "logs"
        / "transcript_full.jsonl"
    )
    # PreInvocation -> busy + captures transcript path
    r1 = client.post(
        "/v1/hooks/antigravity",
        headers=headers,
        json={
            "hookEventName": "PreInvocation",
            "conversationId": "ec33ebf9-0cba-4100-8142-c61503f6c587",
            "rootConversationId": "ec33ebf9-0cba-4100-8142-c61503f6c587",
            "transcriptPath": transcript,
            "cwd": str(tmp_path),
        },
    )
    assert r1.status_code == 200
    assert app.state.sessions.live_of(session_id).hook_transcript == transcript
    assert app.state.directory.get(session_id).state == AgentState.BUSY

    # Subagent Stop must NOT mark root session idle
    r_sub = client.post(
        "/v1/hooks/antigravity",
        headers=headers,
        json={
            "hookEventName": "Stop",
            "conversationId": "11111111-1111-1111-1111-111111111111",
            "rootConversationId": "ec33ebf9-0cba-4100-8142-c61503f6c587",
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
        },
    )
    assert r_sub.status_code == 200
    assert app.state.directory.get(session_id).state == AgentState.BUSY

    # ask_question -> needs_answer with parsed options
    r_ask = client.post(
        "/v1/hooks/antigravity",
        headers=headers,
        json={
            "hookEventName": "PreToolUse",
            "conversationId": "ec33ebf9-0cba-4100-8142-c61503f6c587",
            "rootConversationId": "ec33ebf9-0cba-4100-8142-c61503f6c587",
            "toolCall": {
                "id": "q1",
                "name": "ask_question",
                "args": {"questions": [{"question": "Deploy target?", "options": ["Staging", "Prod"]}]},
            },
        },
    )
    assert r_ask.status_code == 200
    view = app.state.directory.get(session_id)
    assert view.state == AgentState.NEEDS_ANSWER
    assert view.pending is not None
    assert [o.label for o in view.pending.questions[0].options] == ["Staging", "Prod"]

    # Root Stop with ERROR -> error state
    r_err = client.post(
        "/v1/hooks/antigravity",
        headers=headers,
        json={
            "hookEventName": "Stop",
            "conversationId": "ec33ebf9-0cba-4100-8142-c61503f6c587",
            "rootConversationId": "ec33ebf9-0cba-4100-8142-c61503f6c587",
            "terminationReason": "ERROR",
            "error": "quota exceeded",
            "fullyIdle": True,
        },
    )
    assert r_err.status_code == 200
    assert app.state.directory.get(session_id).state == AgentState.ERROR

    # Root Stop normal -> idle
    r_stop = client.post(
        "/v1/hooks/antigravity",
        headers=headers,
        json={
            "hookEventName": "Stop",
            "conversationId": "ec33ebf9-0cba-4100-8142-c61503f6c587",
            "rootConversationId": "ec33ebf9-0cba-4100-8142-c61503f6c587",
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
        },
    )
    assert r_stop.status_code == 200
    assert app.state.directory.get(session_id).state == AgentState.IDLE


def test_antigravity_transcript_agent_id_and_writes() -> None:
    path = (
        "/home/user/.gemini/antigravity-cli/brain/"
        "ec33ebf9-0cba-4100-8142-c61503f6c587/.system_generated/logs/transcript_full.jsonl"
    )
    assert agent_id_of(path) == "ec33ebf9-0cba-4100-8142-c61503f6c587"
    assert isinstance(builder_for(path), AntigravityTranscript)

    builder = AntigravityTranscript()
    lines = [
        json.dumps(
            {
                "type": "USER_INPUT",
                "source": "USER_EXPLICIT",
                "created_at": "2026-12-09T05:54:40Z",
                "content": (
                    "<USER_REQUEST>\nRun the tests\n</USER_REQUEST>\n<ADDITIONAL_METADATA>...</ADDITIONAL_METADATA>"
                ),
            }
        ).encode(),
        json.dumps(
            {
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "created_at": "2026-12-09T05:54:41Z",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": '"pytest -q"'}}],
            }
        ).encode(),
        json.dumps(
            {
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "created_at": "2026-12-09T05:54:45Z",
                "content": "All tests pass.",
            }
        ).encode(),
    ]
    items = builder.feed_lines(lines)
    assert [(i.kind, i.text, i.tool_name) for i in items] == [
        (ConversationItemKind.PROMPT, "Run the tests", None),
        (ConversationItemKind.TOOL, "pytest -q", "run_command"),
        (ConversationItemKind.REPLY, "All tests pass.", None),
    ]
    assert builder.last_reply == "All tests pass."
    assert written_paths("edit_file", {"Path": "/repo/a.py"}, "/repo") == ["/repo/a.py"]
    assert written_paths("write_file", {"Path": "b.py"}, "/repo") == ["/repo/b.py"]


def test_antigravity_screen_rules() -> None:
    rt = load_runtimes(None)["antigravity"]

    sign_in = "\n".join(
        [
            "Welcome to the Antigravity CLI. You are currently not signed in.",
            "",
            "Select login method:",
            "> 1. Google OAuth",
            "  2. Use a Google Cloud project",
            "",
            "  ↑/↓ Navigate · enter Select",
        ]
    )
    assert rt.classify(sign_in).state == AgentState.NEEDS_ANSWER

    trust = "\n".join(
        [
            "Accessing workspace:",
            "/srv/app",
            "Do you trust the contents of this project?",
            "> Yes, I trust this folder",
            "  No, exit",
            "  ↑/↓ Navigate · enter Confirm",
        ]
    )
    trust_res = rt.classify(trust)
    assert trust_res.state == AgentState.NEEDS_TRUST
    assert trust_res.menu is not None
    assert rt.choose_option(AgentState.NEEDS_TRUST, trust_res.menu.options) == "1"

    perm = "\n".join(
        [
            "Run this command?",
            "  pytest -q",
            "",
            "> Yes, allow tool call",
            "  No, deny",
            "  ↑/↓ Navigate · enter Confirm",
        ]
    )
    perm_res = rt.classify(perm)
    assert perm_res.state == AgentState.NEEDS_PERMISSION
    assert perm_res.menu is not None
    assert rt.choose_option(AgentState.NEEDS_PERMISSION, perm_res.menu.options) == "1"

    working = "\n".join(
        [
            "Thinking… (esc to cancel)",
            "────────────────────────────────────────",
            "> ",
            "────────────────────────────────────────",
            "? for shortcuts",
        ]
    )
    assert rt.classify(working).state == AgentState.BUSY

    idle = "\n".join(
        [
            "Antigravity CLI 1.5.27",
            "────────────────────────────────────────",
            "> ",
            "────────────────────────────────────────",
            "? for shortcuts",
        ]
    )
    assert rt.classify(idle).state == AgentState.IDLE
