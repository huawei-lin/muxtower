"""Antigravity CLI hooks, relay, transcript reader, and screen classification tests."""

import asyncio
import io
import json
import os
import shlex
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.agents import antigravity_processes
from muxtower.agents.agy import transcript
from muxtower.agents.antigravity import AntigravityTranscript, last_reply_in
from muxtower.agents.antigravity_processes import TITLE_TTL_SECONDS, AntigravityProcesses
from muxtower.approval.auto import AutoApprover
from muxtower.hooks import agy_event, file_events, mcp_bridge, relay
from muxtower.hooks.antigravity import (
    FLAT_EVENTS,
    HOOK_KEY,
    HOOK_TARGET_ENV,
    MATCHER_EVENTS,
    AntigravityHooks,
    ensure_global_hooks,
    ensure_global_mcp,
)
from muxtower.hooks.events import apply_event
from muxtower.hooks.mcp_bridge import MCP_URL_ENV
from muxtower.hooks.ports import MCP_SERVER, MCP_TOKEN_ENV, HookLaunch
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.search.index import SearchIndex
from muxtower.search.indexer import Indexer, Target
from muxtower.sessions.interrupted import launch_options
from muxtower.sessions.live import HookState, ScreenState, merge
from muxtower.sessions.models import ConversationItemKind, StateSource
from muxtower.sessions.transcript_formats import agent_id_of
from muxtower.sessions.transcripts import Transcripts, builder_for
from muxtower.writes.tracker import written_paths
from tests import screens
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
                "media": [{"mime_type": "image/jpeg", "uri": "/srv/uploaded/shot.jpg"}],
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
                "thinking": "Run the unit tests first.",
                "tool_calls": [{"name": "run_command", "args": {"CommandLine": '"pytest -q"'}}],
            }
        ).encode(),
        json.dumps(
            {
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "created_at": "2026-12-09T05:54:44Z",
                "thinking": "Double check the output.",
            }
        ).encode(),
        json.dumps(
            {
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "created_at": "2026-12-09T05:54:45Z",
                "thinking": "Summarize the result.",
                "content": "All tests pass.",
            }
        ).encode(),
    ]
    items = builder.feed_lines(lines)
    assert [(i.kind, i.text, i.tool_name, i.thinking) for i in items] == [
        (ConversationItemKind.PROMPT, "Run the tests", None, None),
        (ConversationItemKind.TOOL, "pytest -q", "run_command", "Run the unit tests first."),
        (ConversationItemKind.REPLY, "All tests pass.", None, "Double check the output.\n\nSummarize the result."),
    ]
    assert [m.path for m in items[0].media] == ["/srv/uploaded/shot.jpg"]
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
    assert rt.choose_option(AgentState.NEEDS_TRUST, trust_res.menu.options) is None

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

    file_edit = rt.classify(screens.ANTIGRAVITY_FILE_EDIT)
    assert file_edit.state == AgentState.NEEDS_PERMISSION
    assert file_edit.detail == "Accept this file edit?"
    assert file_edit.menu is not None
    assert [(o.key, o.label) for o in file_edit.options] == [
        ("1", "Yes, accept this change"),
        ("2", "No, reject this change"),
    ]
    assert rt.choose_option(AgentState.NEEDS_PERMISSION, file_edit.options) == "1"
    assert [s.key for s in rt.select_steps(file_edit.menu, "1")] == ["Enter"]

    # Cursor on option 2 still classifies and navigates back up to option 1.
    second_selected = screens.ANTIGRAVITY_FILE_EDIT.replace(
        "> 1. Yes, accept this change\n  2. No, reject this change",
        "  1. Yes, accept this change\n> 2. No, reject this change",
    )
    second_res = rt.classify(second_selected)
    assert second_res.state == AgentState.NEEDS_PERMISSION and second_res.menu is not None
    assert second_res.menu.cursor == 1
    assert [s.key for s in rt.select_steps(second_res.menu, "1")] == ["Up", "Enter"]

    # Numbered MCP tool call & shell command prompts with "tab Amend" / "esc to cancel" footers.
    mcp_tool = "\n".join(
        [
            "muxtower/list_sessions",
            "",
            "Allow calling this tool?",
            "> 1. Yes, allow tool call",
            "  2. Yes, and always allow tool 'muxtower/list_sessions' in this conversation",
            "  3. No, deny tool call",
            "",
            "  ↑/↓ Navigate · tab Amend",
            "esc to cancel",
        ]
    )
    mcp_res = rt.classify(mcp_tool)
    assert mcp_res.state == AgentState.NEEDS_PERMISSION and mcp_res.detail == "Allow calling this tool?"
    assert len(mcp_res.options) == 3 and rt.choose_option(AgentState.NEEDS_PERMISSION, mcp_res.options) == "1"

    run_cmd_choices_only = "\n".join(
        [
            "> 1. Yes, run command",
            "  2. No, cancel",
            "",
            "  ↑/↓ Navigate · tab Amend · ctrl+g edit/expand command",
            "esc to cancel",
        ]
    )
    cmd_res = rt.classify(run_cmd_choices_only)
    assert cmd_res.state == AgentState.NEEDS_PERMISSION
    assert rt.choose_option(AgentState.NEEDS_PERMISSION, cmd_res.options) == "1"

    # Past user message with a top divider + `-J` space-padded blank lines right above a Command
    # permission dialog's divider must NOT falsely match `prompt` as an input box and hide the dialog.
    rule60 = "─" * 60
    rule120 = "─" * 120
    past_msg_above_cmd = "\n".join(
        [
            f"{rule60}          ",
            "> Run the check",
            "              ",
            "○ Thought for 11.0s (checking repo status...)",
            "● Ran 3 commands (+2) (ctrl+o to expand)",
            "              ",
            "Command",
            rule120,
            "              ",
            "Requesting permission for:",
            "   chmod 600 ~/.gemini/config/mcp_config.json",
            "",
            "Run this command?",
            "> 1. Yes, run command",
            "  2. Yes, and always allow in this conversation for commands that start with 'chmod 600'",
            "  3. Yes, and always allow for commands that start with 'chmod 600' (Persist to settings.json)",
            "  4. No, cancel",
            "",
            "  ↑/↓ Navigate · tab Amend · ctrl+g edit/expand command",
            "esc to cancel                                                                       Gemini · high",
        ]
    )
    past_res = rt.classify(past_msg_above_cmd)
    assert past_res.state == AgentState.NEEDS_PERMISSION and past_res.rule == "tool-permission"
    assert len(past_res.options) == 4 and rt.choose_option(AgentState.NEEDS_PERMISSION, past_res.options) == "1"

    # Real input box with a running background task strip below it STILL matches `box_at`.
    bg_box = "\n".join(
        [
            rule120,
            ">",
            rule120,
            "  ● [12:00:00] pytest -q running",
            rule120,
            "esc to cancel                                              Gemini · high · 1 task(s) · /tasks",
        ]
    )
    bg_res = rt.classify(bg_box)
    assert bg_res.state == AgentState.BUSY and not bg_res.box_missing
    assert rt.background_tasks_of(bg_box) == ["[12:00:00] pytest -q running"]
    assert rt.background_tasks_of(screens.ANTIGRAVITY_BACKGROUND_WAIT) == ["[12:00:00] pytest -q running"]

    multi_bg = "\n".join(
        [
            "  ● [09:00:00] quoted historical task running",
            rule120,
            ">",
            rule120,
            "  ● [10:08:47] for host in lightsail mac-mini m... running",
            "  ● [10:05:45] 16m timer running",
            rule120,
            "? for shortcuts              auto · Gemini 4 Neon · high",
        ]
    )
    assert rt.background_tasks_of(multi_bg) == [
        "[10:08:47] for host in lightsail mac-mini m... running",
        "[10:05:45] 16m timer running",
    ]
    footer_only = "\n".join(
        [
            rule120,
            ">",
            rule120,
            "? for shortcuts                                             Gemini · low · 2 task(s) · /tasks",
        ]
    )
    assert rt.background_tasks_of(footer_only) == ["2 task(s)"]
    assert rt.background_tasks_keep_busy(rt.background_tasks_of(footer_only)) is False

    # Running subagents in the tray (e.g. Generating / Running / Thinking / narrow truncation) and footer fallback.
    sub_tasks = rt.background_tasks_of(screens.ANTIGRAVITY_SUBAGENT_WAIT)
    assert sub_tasks == ["Agent(self: Daemon Conflict Resolver) · Gemini 4 Neon Generating · 20m42s"]
    assert rt.background_tasks_keep_busy(sub_tasks) is True
    assert rt.classify(screens.ANTIGRAVITY_SUBAGENT_WAIT).state == AgentState.IDLE

    sub_role_with_status_word = "\n".join(
        [
            "  ● Agent(self: Quoted Old Worker) · Gemini 4 Neon  Generating · 5m00s",
            rule120,
            ">",
            rule120,
            "  ● Agent(self: Fix Failed Tests) · Gemini 4 Neon  Running command · 1m05s",
            "  ● Agent(self: Narrow Truncated Wor…",
            "  ● Agent(self: Finished Worker) · Gemini 4 Neon  Completed · 2m10s",
            "  ● Agent(self: Idle Worker) · Gemini 4 Neon  Idle",
            rule120,
            "? for shortcuts                                    auto · Gemini 4 Neon · high · 2 subagent(s)",
        ]
    )
    assert rt.background_tasks_of(sub_role_with_status_word) == [
        "Agent(self: Fix Failed Tests) · Gemini 4 Neon Running command · 1m05s",
        "Agent(self: Narrow Truncated Wor…",
    ]
    sub_footer_only = "\n".join(
        [
            rule120,
            ">",
            rule120,
            "? for shortcuts                          auto · Gemini 4 Neon · high · 1 task(s) · 1 subagent(s) · /tasks",
        ]
    )
    assert rt.background_tasks_of(sub_footer_only) == ["1 task(s)", "1 subagent(s)"]
    assert rt.background_tasks_keep_busy(rt.background_tasks_of(sub_footer_only)) is True
    zero_footer = "\n".join([rule120, ">", rule120, "? for shortcuts · 0 task(s) · 0 subagent(s)"])
    assert rt.background_tasks_of(zero_footer) == []

    # Long wrapped watch event quoting "Allow calling this tool?" must not trigger needs_permission.
    rule = "─" * 120
    for screen in (
        f"{rule}\n> {screens.WATCH_EVENT_WRAPPED}\n{rule}\n? for shortcuts\n",
        f"Summary\n{rule}\n> {screens.WATCH_EVENT_WRAPPED}\n{rule}\n> \n{rule}\n? for shortcuts\n",
        f"{rule}\n> {screens.WATCH_EVENT_WRAPPED}\n",
    ):
        assert rt.classify(screen).state == AgentState.IDLE

    working = "\n".join(
        [
            "────────────────────────────────────────",
            "> ",
            "────────────────────────────────────────",
            "esc to cancel                                     Gemini 4 Neon · high",
        ]
    )
    assert rt.classify(working).state == AgentState.BUSY

    # Capitalized "Esc to cancel" (e.g. side-question thinking indicator) also classifies as busy.
    assert rt.classify("Thinking... (Enter/Esc to cancel)\n").state == AgentState.BUSY

    # A finished reply mentioning "esc to cancel" or quoting a Braille spinner above "? for shortcuts" stays idle.
    done_quoting_esc = "\n".join(
        [
            "  Updated the status bar rule so esc to cancel and Esc to interrupt work cleanly.",
            "────────────────────────────────────────",
            "> ",
            "────────────────────────────────────────",
            "? for shortcuts                                   Gemini 4 Neon · high",
        ]
    )
    assert rt.classify(done_quoting_esc).state == AgentState.IDLE

    done_quoting_spinner = "\n".join(
        [
            "⣯  Generating...",
            "────────────────────────────────────────",
            "> ",
            "────────────────────────────────────────",
            "? for shortcuts                                   Gemini 4 Neon · high",
        ]
    )
    assert rt.classify(done_quoting_spinner).state == AgentState.IDLE

    draft_quoting_esc = "\n".join(
        [
            "────────────────────────────────────────",
            "> esc to cancel",
            "────────────────────────────────────────",
            "? for shortcuts",
        ]
    )
    assert rt.classify(draft_quoting_esc).state == AgentState.IDLE

    # Queued follow-up replaces the "esc to cancel" footer; the Braille spinner above the box keeps it busy.
    queued = rt.classify(screens.ANTIGRAVITY_QUEUED_BUSY)
    assert (queued.state, queued.rule) == (AgentState.BUSY, "working-spinner")

    # An idle screen with a running task strip (which also shows for daemon dev servers) stays idle by screen alone.
    assert rt.classify(screens.ANTIGRAVITY_BACKGROUND_WAIT).state == AgentState.IDLE

    # A Braille spinner scrolled well above the prompt box does not keep an idle session busy.
    scrolled_spinner = "\n".join(
        [
            "⣟  Old spinner output",
            *("  normal line" for _ in range(15)),
            "────────────────────────────────────────",
            "> ",
            "────────────────────────────────────────",
            "? for shortcuts",
        ]
    )
    assert rt.classify(scrolled_spinner).state == AgentState.IDLE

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

    # Inline slash-command / mention autocomplete popups below the input box ("tab Complete") must NOT
    # be misclassified as a `question` dialog (which would hold user input) or as `working`.
    slash_popup = "\n".join(
        [
            "你想走哪一种？如果要选 1，说一声我就帮你装 Node。",
            "",
            "──────────────────────────────────────",
            "> ",
            "──────────────────────────────────────",
            "> /browser   Invoke a browser agent for web tasks.",
            "",
            "  ↑/↓ Navigate · enter Select · tab Complete",
            "  esc to cancel                 auto · Gemini 4 Neon · high",
        ]
    )
    slash_res = rt.classify(slash_popup)
    assert slash_res.state == AgentState.IDLE and not slash_res.box_missing

    multi_slash_popup = "\n".join(
        [
            "──────────────────────────────────────",
            "> /",
            "──────────────────────────────────────",
            "> /browser   Invoke a browser agent for web tasks.",
            "  /compact   Compact conversation history.",
            "  /goal      Run a long-running goal.",
            "  /learn     Persist a rule or skill.",
            "  /model     Switch active model.",
            "  /plan      Enter plan mode.",
            "",
            "  ↑/↓ Navigate · enter Select · tab Complete",
            "  esc to cancel                 auto · Gemini 4 Neon · high",
        ]
    )
    multi_slash_res = rt.classify(multi_slash_popup)
    assert multi_slash_res.state == AgentState.IDLE and not multi_slash_res.box_missing

    mention_popup = "\n".join(
        [
            "──────────────────────────────────────",
            "> check @src",
            "──────────────────────────────────────",
            "> src/app.ts",
            "  src/index.ts",
            "",
            "  ↑/↓ Navigate · enter Select · tab Complete",
            "  esc to cancel                 auto · Gemini 4 Neon · high",
        ]
    )
    mention_res = rt.classify(mention_popup)
    assert mention_res.state == AgentState.IDLE and not mention_res.box_missing

    # Even when a tall multi-line draft pushes the top rule above prompt_last_lines, the "tab Complete"
    # footer must not trigger `question` or `working`.
    tall_draft_popup = "\n".join(
        [
            "──────────────────────────────────────",
            "> line 1",
            *(f"line {i}" for i in range(2, 30)),
            "──────────────────────────────────────",
            "> /browser   Invoke a browser agent for web tasks.",
            "",
            "  ↑/↓ Navigate · enter Select · tab Complete",
            "  esc to cancel                 auto · Gemini 4 Neon · high",
        ]
    )
    assert rt.classify(tall_draft_popup).state == AgentState.IDLE

    # While actively working (Braille spinner above the box), an open autocomplete popup still classifies as BUSY.
    busy_slash_popup = "\n".join(
        [
            "⣯  Generating...",
            "──────────────────────────────────────",
            "> /br",
            "──────────────────────────────────────",
            "> /browser   Invoke a browser agent for web tasks.",
            "",
            "  ↑/↓ Navigate · enter Select · tab Complete",
            "  esc to cancel                 auto · Gemini 4 Neon · high",
        ]
    )
    busy_slash_res = rt.classify(busy_slash_popup)
    assert (busy_slash_res.state, busy_slash_res.rule) == (AgentState.BUSY, "working-spinner")
    assert not busy_slash_res.box_missing

    # Real interactive ask_question menus (no "tab Complete") still classify as needs_answer.
    ask_question = "\n".join(
        [
            "Question",
            "──────────────────────────────────────",
            "",
            "Question 1/1: Pick an option",
            "> 1. Option A",
            "  2. Option B",
            "",
            "  ↑/↓ Navigate · enter Submit · esc Skip",
            "esc to cancel",
        ]
    )
    ask_res = rt.classify(ask_question)
    assert (ask_res.state, ask_res.rule) == (AgentState.NEEDS_ANSWER, "question")


def test_hook_transcript_survives_restart_and_stop_extracts_last_reply(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    res = client.post(
        "/v1/sessions",
        json={"runtime": "antigravity", "cwd": str(tmp_path), "prompt": "Say hi"},
        headers=auth,
    )
    assert res.status_code == 201, res.text
    session_id = res.json()["id"]
    pane = next(iter(tmux.panes.values()))
    # Initial prompt uses `--prompt-interactive={prompt}` rather than `--` (agy rejects positional prompts).
    assert pane.argv[-1] == "--prompt-interactive=Say hi"
    assert pane.env[MCP_URL_ENV].endswith("/v1/mcp")
    assert pane.env[MCP_TOKEN_ENV].startswith(f"session.{session_id}.")

    transcript = (
        tmp_path
        / ".gemini"
        / "antigravity-cli"
        / "brain"
        / "ec33ebf9-0cba-4100-8142-c61503f6c587"
        / ".system_generated"
        / "logs"
        / "transcript_full.jsonl"
    )
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text(
        "\n".join(
            [
                json.dumps(
                    {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "<USER_REQUEST>Hi</USER_REQUEST>"}
                ),
                json.dumps({"type": "PLANNER_RESPONSE", "content": "Hello from Antigravity!"}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    target = json.loads((app.state.sessions.hook_files / f"{session_id}.antigravity.json").read_text())
    headers = {"Authorization": f"Bearer {target['token']}", "X-Muxtower-Session": session_id}
    r_stop = client.post(
        "/v1/hooks/antigravity",
        headers=headers,
        json={
            "hookEventName": "Stop",
            "conversationId": "ec33ebf9-0cba-4100-8142-c61503f6c587",
            "rootConversationId": "ec33ebf9-0cba-4100-8142-c61503f6c587",
            "transcriptPath": str(transcript),
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
        },
    )
    assert r_stop.status_code == 200
    assert app.state.directory.get(session_id).last_message == "Hello from Antigravity!"

    # Simulate daemon restart: drop in-memory live state, reload from SQLite, and tick monitor.
    app.state.sessions.live.clear()
    reloaded = app.state.sessions.live_of(session_id)
    assert reloaded.hook_transcript == str(transcript)
    assert reloaded.last_message == "Hello from Antigravity!"
    app.state.monitor.tick()
    view = app.state.directory.get(session_id)
    assert view.capabilities.conversation is True
    assert view.last_message == "Hello from Antigravity!"


def test_antigravity_launch_options_drop_initial_prompt() -> None:
    rt = load_runtimes(None)["antigravity"]
    assert launch_options(["--mode", "auto", "--prompt-interactive=first prompt"], rt.config) == ["--mode", "auto"]
    assert launch_options(["--mode", "auto", "--prompt-interactive", "first prompt"], rt.config) == ["--mode", "auto"]
    assert launch_options(["--mode", "plan", "--conversation", "abc"], rt.config) == ["--mode", "plan"]
    assert launch_options(["--model", "gemini", "--", "positional"], rt.config) == ["--model", "gemini"]


def test_ensure_global_mcp_preserves_servers_and_handles_empty_file(tmp_path: Path) -> None:
    mcp_file = tmp_path / "mcp_config.json"
    mcp_file.write_text("", encoding="utf-8")  # agy initializes an empty 0-byte file
    assert ensure_global_mcp(mcp_file) == mcp_file
    data = json.loads(mcp_file.read_text(encoding="utf-8"))
    assert MCP_SERVER in data["mcpServers"]
    assert data["mcpServers"][MCP_SERVER]["disabled"] is False
    assert "mcp_bridge.py" in data["mcpServers"][MCP_SERVER]["args"][-1]

    # Preserves other user-configured servers.
    mcp_file.write_text(json.dumps({"mcpServers": {"custom": {"url": "https://example.com/mcp"}}}), encoding="utf-8")
    assert ensure_global_mcp(mcp_file) == mcp_file
    merged = json.loads(mcp_file.read_text(encoding="utf-8"))
    assert merged["mcpServers"]["custom"] == {"url": "https://example.com/mcp"}
    assert MCP_SERVER in merged["mcpServers"]

    # Leaves malformed non-empty JSON untouched.
    mcp_file.write_text("{not valid json", encoding="utf-8")
    assert ensure_global_mcp(mcp_file) is None
    assert mcp_file.read_text(encoding="utf-8") == "{not valid json"


def test_mcp_bridge_inactive_and_active_forwarding() -> None:
    # Inactive mode (outside muxtower): responds cleanly with empty tools and -32601 for discovery.
    discover_raw = mcp_bridge.handle_line(b'{"jsonrpc":"2.0","id":1,"method":"server/discover"}', None, None) or ""
    discover = json.loads(discover_raw)
    assert discover["error"]["code"] == -32601
    init = json.loads(mcp_bridge.handle_line(b'{"jsonrpc":"2.0","id":2,"method":"initialize"}', None, None) or "")
    assert init["result"]["serverInfo"]["name"] == "muxtower"
    listed = json.loads(mcp_bridge.handle_line(b'{"jsonrpc":"2.0","id":3,"method":"tools/list"}', None, None) or "")
    assert listed["result"] == {"tools": []}
    assert mcp_bridge.handle_line(b'{"jsonrpc":"2.0","method":"notifications/initialized"}', None, None) is None

    # Active mode: forwards JSON-RPC with bearer auth and drops 202 notifications.
    seen: list[tuple[str, str, bytes]] = []

    class FakeMcp(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.path, self.headers.get("Authorization", ""), body))
            msg = json.loads(body)
            if "id" not in msg:
                self.send_response(202)
                self.end_headers()
                return
            reply = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": [{"name": "my_team"}]}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *_: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), FakeMcp)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/v1/mcp"
        # Run as real isolated `-I -S` subprocess to guarantee stdlib-only startup.
        cmd, args = mcp_bridge.bridge_command()
        env = {"PATH": "", MCP_URL_ENV: url, MCP_TOKEN_ENV: "session.s1.tok"}
        stdin_data = "\n".join(
            [
                '{"jsonrpc":"2.0","method":"notifications/initialized"}',
                '{"jsonrpc":"2.0","id":7,"method":"tools/list"}',
                "",
            ]
        )
        proc = subprocess.run(  # noqa: S603 - isolated Python bridge script
            [cmd, *args], input=stdin_data, capture_output=True, text=True, env=env, check=True
        )
        out_lines = [line for line in proc.stdout.splitlines() if line.strip()]
        assert len(out_lines) == 1
        assert json.loads(out_lines[0])["result"]["tools"] == [{"name": "my_team"}]
        assert seen[0][0] == "/v1/mcp"
        assert seen[0][1] == "Bearer session.s1.tok"
    finally:
        server.shutdown()
        server.server_close()


def test_antigravity_processes_and_search_indexer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    conv_id = "8e0cbcbb-95f0-4855-acfb-d46c3b318b84"
    home = tmp_path / ".gemini" / "antigravity-cli"
    lock = home / "presence" / f"{conv_id}.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text("", encoding="utf-8")

    transcript = home / "brain" / conv_id / ".system_generated" / "logs" / "transcript_full.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "type": "USER_INPUT",
                        "source": "USER_EXPLICIT",
                        "content": "<USER_REQUEST>Explain quantum entanglement</USER_REQUEST>",
                    }
                ),
                json.dumps({"type": "PLANNER_RESPONSE", "content": "Entanglement links photon polarizations."}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    db_path = home / "conversation_summaries.db"
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE conversation_summaries (conversation_id text PRIMARY KEY, title text)")
        db.execute("INSERT INTO conversation_summaries VALUES (?, ?)", (conv_id, "Quantum Notes"))

    monkeypatch.setattr("muxtower.agents.antigravity_processes.family", lambda pid, *_: [pid])
    monkeypatch.setattr("muxtower.agents.antigravity_processes.open_files", lambda pids, *_: [str(lock)])

    procs = AntigravityProcesses(antigravity_home=home)
    assert procs.transcript(42) == str(transcript)
    assert procs.transcript_for(conv_id) == str(transcript)
    assert procs.name(42) == "Quantum Notes"
    assert procs.remote_id(42) is None
    assert last_reply_in(str(transcript)) == "Entanglement links photon polarizations."

    # Search indexer indexes Antigravity transcripts (not just Claude/Codex).
    index = SearchIndex(tmp_path / "search.db")
    indexer = Indexer(index, directory=None, archive=None, enabled=lambda: True)
    added, _ = indexer._file(Target(f"file:{transcript}", "s1", path=str(transcript)), None, 1_000_000)
    assert added == 2
    hits = index.search("entanglement", limit=10)
    assert any(h.session == "s1" for h in hits)

    # Works even when antigravity_home is reached through a symlink (e.g. /var -> /private/var).
    link_home = tmp_path / "symlink-home"
    link_home.symlink_to(home)
    monkeypatch.setattr("muxtower.agents.antigravity_processes.open_files", lambda pids, *_: [str(lock.resolve())])
    linked_procs = AntigravityProcesses(antigravity_home=link_home)
    assert linked_procs.transcript(42) == str(transcript.resolve())
    assert linked_procs.name(42) == "Quantum Notes"


def test_antigravity_file_edit_pops_up_and_auto_approves(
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
    sid = res.json()["id"]
    pane = next(iter(tmux.panes.values()))
    target = json.loads((app.state.sessions.hook_files / f"{sid}.antigravity.json").read_text())
    hook_headers = {"Authorization": f"Bearer {target['token']}", "X-Muxtower-Session": sid}

    assert (
        client.post(
            "/v1/hooks/antigravity",
            headers=hook_headers,
            json={"hookEventName": "PreToolUse", "toolCall": {"id": "e1", "name": "edit_file", "args": {}}},
        ).status_code
        == 200
    )
    pane.screen = screens.ANTIGRAVITY_FILE_EDIT
    tick = app.state.monitor.tick()
    assert sid in tick.attention
    session = client.get(f"/v1/sessions/{sid}", headers=auth).json()
    assert session["state"] == "needs_permission" and session["needs_attention"]
    assert session["pending"]["detail"] == "Accept this file edit?"
    assert session["pending"]["recommended"] == "1"
    assert [o["label"] for o in session["pending"]["options"]] == [
        "Yes, accept this change",
        "No, reject this change",
    ]

    assert client.patch(f"/v1/sessions/{sid}", json={"auto_approve": True}, headers=auth).status_code == 200
    pane.sent.clear()
    approver = AutoApprover(app.state.approvals, app.state.audit)
    asyncio.run(approver._try(sid))
    assert pane.sent == [("key", "Enter")]


def test_antigravity_stop_with_fully_idle_false_stays_busy_until_fully_idle(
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
    sid = res.json()["id"]
    pane = next(iter(tmux.panes.values()))
    target = json.loads((app.state.sessions.hook_files / f"{sid}.antigravity.json").read_text())
    headers = {"Authorization": f"Bearer {target['token']}", "X-Muxtower-Session": sid}
    root_id = "ec33ebf9-0cba-4100-8142-c61503f6c587"
    sub_id = "11111111-1111-1111-1111-111111111111"

    # Root pauses while a background task or subagent is still running: Stop arrives with fullyIdle=False.
    pane.screen = screens.ANTIGRAVITY_BACKGROUND_WAIT
    app.state.monitor.tick()
    assert (
        client.post(
            "/v1/hooks/antigravity",
            headers=headers,
            json={
                "hookEventName": "Stop",
                "conversationId": root_id,
                "rootConversationId": root_id,
                "terminationReason": "NO_TOOL_CALL",
                "fullyIdle": False,
            },
        ).status_code
        == 200
    )
    live = app.state.sessions.live_of(sid)
    assert live.hook is not None and live.hook.state == AgentState.BUSY and live.hook.background is True
    assert app.state.directory.get(sid).state == AgentState.BUSY

    # Background wait stays BUSY past busy_stale and busy_stale_hidden while live background tasks show on screen,
    # and expires on busy_stale once the tray clears on an idle prompt box (e.g. if a Stop hook was missed).
    rt = load_runtimes(None)["antigravity"]
    stale, hidden = rt.config.busy_stale_seconds, rt.config.busy_stale_hidden
    bg_screen = ScreenState(rt.classify(screens.ANTIGRAVITY_BACKGROUND_WAIT), screens.ANTIGRAVITY_BACKGROUND_WAIT, 1.0)
    hook = HookState(AgentState.BUSY, at=0.0, background=True)
    still_running = merge(
        hook, bg_screen, now=1.0 + hidden + 1, busy_stale=stale, busy_stale_hidden=hidden, has_background_tasks=True
    )
    assert (still_running.state, still_running.source) == (AgentState.BUSY, StateSource.HOOK)
    expired = merge(
        hook, bg_screen, now=1.0 + stale + 1, busy_stale=stale, busy_stale_hidden=hidden, has_background_tasks=False
    )
    assert (expired.state, expired.source) == (AgentState.IDLE, StateSource.STALE_HOOK)

    # HookState.dump/load preserves background (and defaults missing field to False for older rows).
    assert HookState.load(hook.dump()).background is True
    legacy = json.loads(hook.dump())
    legacy.pop("background")
    assert HookState.load(json.dumps(legacy)).background is False

    # Subagent activity keeps background=True while refreshing busy.
    assert (
        client.post(
            "/v1/hooks/antigravity",
            headers=headers,
            json={
                "hookEventName": "PostToolUse",
                "conversationId": sub_id,
                "rootConversationId": root_id,
            },
        ).status_code
        == 200
    )
    assert live.hook is not None and live.hook.state == AgentState.BUSY and live.hook.background is True

    # Once all non-daemon work finishes (or only daemon tasks remain), Stop with fullyIdle=True marks the session idle.
    assert (
        client.post(
            "/v1/hooks/antigravity",
            headers=headers,
            json={
                "hookEventName": "Stop",
                "conversationId": root_id,
                "rootConversationId": root_id,
                "terminationReason": "NO_TOOL_CALL",
                "fullyIdle": True,
            },
        ).status_code
        == 200
    )
    assert live.hook is not None and live.hook.state == AgentState.IDLE and live.hook.background is False
    assert app.state.directory.get(sid).state == AgentState.IDLE

    # A late subagent hook arriving after the root session is already IDLE must not flip it back to BUSY.
    assert (
        client.post(
            "/v1/hooks/antigravity",
            headers=headers,
            json={
                "hookEventName": "Stop",
                "conversationId": sub_id,
                "rootConversationId": root_id,
                "terminationReason": "NO_TOOL_CALL",
                "fullyIdle": True,
            },
        ).status_code
        == 200
    )
    assert app.state.directory.get(sid).state == AgentState.IDLE

    # A visibly running subagent in the tray keeps the session BUSY even across a long silent Generating stretch
    # (past busy_stale_seconds and busy_stale_hidden_seconds), on an IDLE hook, or with no hook (adopted pane),
    # and clears immediately back to IDLE once the subagent disappears from the tray.
    pane.screen = screens.ANTIGRAVITY_SUBAGENT_WAIT
    app.state.monitor.tick()
    sub_view = app.state.directory.get(sid)
    assert sub_view.state == AgentState.BUSY
    assert sub_view.background_tasks == ["Agent(self: Daemon Conflict Resolver) · Gemini 4 Neon Generating · 20m42s"]

    # Even with an old BackgroundWait hook past busy_stale_seconds, the detected subagent prevents STALE_HOOK.
    live.hook = HookState(AgentState.BUSY, at=time.monotonic() - hidden - 30, background=True)
    app.state.monitor.tick()
    assert app.state.directory.get(sid).state == AgentState.BUSY

    # Once the subagent finishes and clears from the tray, Stop(fullyIdle=True) returns the session to IDLE.
    pane.screen = "\n".join(["─" * 60, ">", "─" * 60, "? for shortcuts"])
    live.hook = HookState(AgentState.IDLE, at=time.monotonic())
    app.state.monitor.tick()
    done_view = app.state.directory.get(sid)
    assert done_view.state == AgentState.IDLE
    assert done_view.background_tasks == []
    assert live.hook is not None and live.hook.state == AgentState.IDLE
    assert app.state.directory.get(sid).state == AgentState.IDLE


def test_antigravity_processes_caches_proc_scans_and_titles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    conv1 = "8e0cbcbb-95f0-4855-acfb-d46c3b318b84"
    conv2 = "9f1dcdcc-06a1-4966-bd0c-e57d4c429c95"
    home = tmp_path / ".gemini" / "antigravity-cli"
    proc = tmp_path / "proc"

    def stat_line(pid: int, parent: int, ticks: int) -> str:
        return f"{pid} (agy) " + " ".join(["S", str(parent)] + ["0"] * 17 + [str(ticks)])

    (proc / "100" / "task" / "100").mkdir(parents=True)
    (proc / "100" / "stat").write_text(stat_line(100, 1, 1000))
    (proc / "100" / "task" / "100" / "children").write_text("")
    (proc / "100" / "fd").mkdir()

    now = [500.0]
    monkeypatch.setattr(antigravity_processes.time, "monotonic", lambda: now[0])

    scans = 0
    real_family = antigravity_processes.family

    def counted_family(*args: object, **kwargs: object) -> object:
        nonlocal scans
        scans += 1
        return real_family(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(antigravity_processes, "family", counted_family)

    # Without a presence/ directory, no /proc traversal happens.
    procs = AntigravityProcesses(antigravity_home=home, proc=proc)
    assert procs.transcript(100) is None
    assert procs.name(100) is None
    assert scans == 0

    # Set up lock, transcript, and conversation_summaries.db for conv1.
    presence = home / "presence"
    presence.mkdir(parents=True)
    lock1 = presence / f"{conv1}.lock"
    lock1.write_text("", encoding="utf-8")
    os.symlink(str(lock1), proc / "100" / "fd" / "3")

    t1 = home / "brain" / conv1 / ".system_generated" / "logs" / "transcript_full.jsonl"
    t1.parent.mkdir(parents=True)
    t1.write_text("", encoding="utf-8")
    t2 = home / "brain" / conv2 / ".system_generated" / "logs" / "transcript_full.jsonl"
    t2.parent.mkdir(parents=True)
    t2.write_text("", encoding="utf-8")

    db_path = home / "conversation_summaries.db"
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE conversation_summaries (conversation_id text PRIMARY KEY, title text)")
        db.execute("INSERT INTO conversation_summaries VALUES (?, ?)", (conv1, "Initial Title"))
        db.execute("INSERT INTO conversation_summaries VALUES (?, ?)", (conv2, "Second Title"))

    queries = 0
    real_query = procs._query

    def counted_query(sql: str, args: tuple[object, ...]) -> list[tuple[object, ...]]:
        nonlocal queries
        queries += 1
        return real_query(sql, args)

    monkeypatch.setattr(procs, "_query", counted_query)

    # First transcript() scans /proc once; subsequent transcript() and name() reuse the cached conv_id.
    assert procs.transcript(100) == str(t1.resolve())
    assert procs.name(100) == "Initial Title"
    assert procs.transcript(100) == str(t1.resolve())
    assert procs.name(100) == "Initial Title"
    assert scans == 1
    assert queries == 1

    # Title stays cached within TITLE_TTL_SECONDS even if SQLite changes; refreshes once TTL expires.
    with sqlite3.connect(db_path) as db:
        db.execute("UPDATE conversation_summaries SET title = ? WHERE conversation_id = ?", ("Updated Title", conv1))
    now[0] += TITLE_TTL_SECONDS - 1.0
    assert procs.name(100) == "Initial Title"
    assert queries == 1
    now[0] += 2.0
    assert procs.name(100) == "Updated Title"
    assert queries == 2
    assert scans == 1

    # PID reuse (start_ticks changes in /proc/<pid>/stat) invalidates the cache and rescans.
    (proc / "100" / "stat").write_text(stat_line(100, 1, 9999))
    assert procs.transcript(100) == str(t1.resolve())
    assert scans == 2

    # Replacing the lock file changes presence/ mtime -> rescans and discovers conv2.
    lock1.unlink()
    lock2 = presence / f"{conv2}.lock"
    lock2.write_text("", encoding="utf-8")
    (proc / "100" / "fd" / "3").unlink()
    os.symlink(str(lock2), proc / "100" / "fd" / "3")
    st = presence.stat()
    os.utime(presence, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
    assert procs.transcript(100) == str(t2.resolve())
    assert procs.name(100) == "Second Title"
    assert scans == 3

    # Removing the lock file invalidates cache even without bumping presence/ mtime explicitly.
    lock2.unlink()
    (proc / "100" / "fd" / "3").unlink()
    assert procs.transcript(100) is None
    assert scans == 4


def test_antigravity_multi_select_ask_question_toggles_with_space_and_submits_with_enter() -> None:
    from muxtower.approval.answers import TerminalAnswers
    from muxtower.runtimes.models import PendingQuestion, QuestionOption
    from muxtower.runtimes.spec import Step, load_runtimes

    rt = load_runtimes(None)["antigravity"]
    assert rt.config.approve.toggle_key == "Space"

    q1 = PendingQuestion(
        question="Which parts are unclear?",
        multi_select=True,
        options=[
            QuestionOption(label="Too many abstract symbols"),
            QuestionOption(label="Too many blocks and arrows"),
            QuestionOption(label="Where hooks attach in layers"),
        ],
    )
    q2 = PendingQuestion(
        question="Preferred diagram style?",
        multi_select=False,
        options=[
            QuestionOption(label="(Recommended) Concrete storyboard"),
            QuestionOption(label="Minimal vector sketch"),
            QuestionOption(label="Layer-by-layer dataflow"),
        ],
    )
    questions = [q1, q2]
    tab, cursor = 0, 0
    ticked: list[set[str]] = [set(), set()]
    picked: list[list[str]] = [[], []]
    submitted = False
    rule = "─" * 100

    def screen() -> str:
        if submitted:
            return f"⡿  Working...\n{rule}\n> Auto mode\n{rule}\nesc to cancel\n"
        q = questions[tab]
        lines = ["Question", rule, "", f"Question {tab + 1}/2: {q.question}", ""]
        for i, o in enumerate(q.options):
            box = ("[x] " if o.label in ticked[tab] else "[ ] ") if q.multi_select else ""
            lines.append(f"{'>' if cursor == i else ' '} {i + 1}. {box}{o.label}")
        lines += [
            f"{'>' if cursor == len(q.options) else ' '} {len(q.options) + 1}. Write-in...",
            "",
            (
                "  ↑/↓ Navigate · → Next · space Toggle · enter Submit · esc Skip"
                if q.multi_select
                else "  ↑/↓ Navigate · ← Back · enter Submit All · esc Skip"
            ),
            "esc to cancel",
        ]
        return "\n".join(lines)

    def send(steps: list[Step]) -> None:
        nonlocal tab, cursor, submitted
        for step in steps:
            q = questions[tab]
            if step.key == "Down":
                cursor = min(cursor + 1, len(q.options))
            elif step.key == "Up":
                cursor = max(cursor - 1, 0)
            elif step.key == "Space" and q.multi_select and cursor < len(q.options):
                ticked[tab] ^= {q.options[cursor].label}
            elif step.key == "Enter" and cursor < len(q.options):
                if q.multi_select:
                    picked[tab] = [o.label for o in q.options if o.label in ticked[tab]]
                else:
                    picked[tab] = [q.options[cursor].label]
                tab, cursor = tab + 1, 0
                if tab == len(questions):
                    submitted = True

    TerminalAnswers(rt, screen, send, sleep=lambda _: None).run(
        questions,
        [["Where hooks attach in layers", "Too many abstract symbols"], ["Layer-by-layer dataflow"]],
    )
    assert submitted
    assert picked == [["Too many abstract symbols", "Where hooks attach in layers"], ["Layer-by-layer dataflow"]]


@pytest.mark.parametrize(
    ("runtime_name", "autocomplete_screen"),
    [
        (
            "antigravity",
            "\n".join(
                [
                    "你想走哪一种？如果要选 1，说一声我就帮你装 Node。",
                    "",
                    "──────────────────────────────────────",
                    "> ",
                    "──────────────────────────────────────",
                    "> /browser   Invoke a browser agent for web tasks.",
                    "",
                    "  ↑/↓ Navigate · enter Select · tab Complete",
                    "  esc to cancel                 auto · Gemini 4 Neon · high",
                ]
            ),
        ),
        (
            "claude-code",
            "\n".join(
                [
                    "──────────────────────────────────────",
                    "❯ ",
                    "──────────────────────────────────────",
                    "  /compact  Clear conversation history but keep a summary",
                    "  ? for shortcuts",
                ]
            ),
        ),
        (
            "codex",
            "\n".join(
                [
                    "› ",
                    "",
                    "  /model  choose what model and reasoning effort to use",
                ]
            ),
        ),
    ],
)
def test_slash_autocomplete_popup_sends_message_instead_of_holding(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    runtime_name: str,
    autocomplete_screen: str,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    res = client.post("/v1/sessions", json={"runtime": runtime_name, "cwd": str(tmp_path)}, headers=auth)
    assert res.status_code == 201, res.text
    sid = res.json()["id"]
    [pane] = tmux.panes.values()
    pane.screen = autocomplete_screen
    app.state.monitor.tick()

    if runtime_name == "antigravity":
        target = json.loads((app.state.sessions.hook_files / f"{sid}.antigravity.json").read_text())
        assert (
            client.post(
                "/v1/hooks/antigravity",
                json={
                    "hookEventName": "Stop",
                    "conversationId": "conv-1",
                    "rootConversationId": "conv-1",
                    "fullyIdle": True,
                },
                headers={"Authorization": f"Bearer {target['token']}", "X-Muxtower-Session": sid},
            ).status_code
            == 200
        )

    session = client.get(f"/v1/sessions/{sid}", headers=auth).json()
    assert session["state"] == "idle"
    assert session["pending"] is None

    sent = client.post(
        f"/v1/sessions/{sid}/input",
        json={"text": "选 1，帮我装 Node", "enter": True},
        headers=auth,
    )
    assert sent.status_code == 204, sent.text
    assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["held_inputs"] == []
    assert ("paste", "选 1，帮我装 Node") in pane.sent

    # A genuine ask_question dialog on Antigravity dismisses on Escape and never types raw text into the menu
    # (falling back to held auto-delivery when the menu stays open past the wait window).
    if runtime_name == "antigravity":
        app.state.directory._sleep = lambda _: None
        app.state.directory._dismiss_poll = 0.01
        app.state.directory._dismiss_wait = 0.05
        pane.sent.clear()
        pane.screen = "\n".join(
            [
                "Question",
                "──────────────────────────────────────",
                "",
                "Question 1/1: Pick an option",
                "> 1. Option A",
                "  2. Option B",
                "",
                "  ↑/↓ Navigate · enter Submit · esc Skip",
                "esc to cancel",
            ]
        )
        app.state.monitor.tick()
        held = client.post(
            f"/v1/sessions/{sid}/input",
            json={"text": "do not type into menu", "enter": True},
            headers=auth,
        )
        assert held.status_code == 202, held.text
        assert pane.sent == [("key", "Escape")]
        waiting = client.get(f"/v1/sessions/{sid}", headers=auth).json()["held_inputs"]
        assert len(waiting) == 1 and waiting[0]["delivery"] == "auto"


def test_terminal_runtime(tmp_path: Path) -> None:
    runtime = load_runtimes(None)["antigravity"]
    config = runtime.config
    assert config.binary == "agy" and not config.mcp_env
    assert config.prompt_args == ["--prompt-interactive={prompt}"]
    assert config.resume == ["--conversation"]
    assert runtime.classify("Choose your color scheme:   │ preview\n✗ error: sample").state == AgentState.NEEDS_TRUST
    assert runtime.classify("Data Use").state == AgentState.NEEDS_TRUST
    assert runtime.classify("Review the Data Use settings").state == AgentState.IDLE
    assert runtime.classify(screens.AGY_TRUST).state == AgentState.NEEDS_TRUST
    assert runtime.classify(screens.AGY_TRUST + "\n" + screens.AGY_READY).state == AgentState.IDLE
    assert runtime.classify(screens.AGY_BUSY).state == AgentState.BUSY
    (tmp_path / "antigravity.toml").write_text('name="antigravity"\nbinary="agy-headless"')
    assert load_runtimes(tmp_path)["antigravity"].config.binary == "agy-headless"


def test_file_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / ".gemini/config/hooks.json"
    config.parent.mkdir(parents=True)
    other = {"first": {"command": "echo }"}, "second": {"value": "another } brace"}}
    config.write_text(json.dumps(other))
    file_events.configure(False, tmp_path)
    assert file_events.installed_note()
    assert list(json.loads(config.read_text())) == [*other, file_events.TAG]
    monkeypatch.setenv("MUXTOWER_EVENT_DIR", str(tmp_path))
    monkeypatch.delenv("MUXTOWER_SESSION_ID", raising=False)
    agy_event.append()
    monkeypatch.setenv("MUXTOWER_SESSION_ID", "0123456789ab")
    path = tmp_path / "0123456789ab.events"
    path.touch()
    for name in ("PreInvocation", "Stop"):
        body = dict(hookEventName=name, conversationId="example", transcriptPath=str(tmp_path), lastUserInput="skip")
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(body)))
        agy_event.append()
    assert set(json.loads(path.read_text().splitlines()[0])) == {"event", "conversationId", "transcriptPath", "ts"}
    offset, events = file_events.read_events(path, 0)
    assert [apply_event(None, e).state for e in events] == [AgentState.BUSY, AgentState.IDLE]
    assert file_events.read_events(path, offset) == (offset, [])
    file_events.configure(True, tmp_path)
    assert config.read_text() == json.dumps(other)
    assert not file_events.installed_note()
    config.unlink()
    file_events.configure(False, tmp_path)
    file_events.configure(True, tmp_path)
    assert not config.exists()


@pytest.mark.parametrize("state", [AgentState.BUSY, AgentState.IDLE])
def test_hook_behind_workspace_trust(state: AgentState) -> None:
    runtime = load_runtimes(None)["antigravity"]
    screen = ScreenState(runtime.classify(screens.AGY_TRUST), screens.AGY_TRUST, 1, dialog_authoritative=True)
    assert merge(HookState(state, 2), screen, 3).state == AgentState.NEEDS_TRUST


def test_transcript_identity_and_paging(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    cid = "11111111-2222-4333-8444-555555555555"
    folder = tmp_path / ".gemini/antigravity-cli/brain" / cid / ".system_generated/logs"
    folder.mkdir(parents=True)
    path = folder / "transcript.jsonl"
    full = str(folder / "transcript_full.jsonl")
    assert transcript(cid, full) == str(path)
    assert transcript("wrong", full) is None
    assert transcript(cid, str(tmp_path / "transcript.jsonl")) is None
    path.symlink_to(tmp_path / "elsewhere")
    assert transcript(cid, full) is None
    path.unlink()
    rows = [
        dict(type="USER_INPUT", content="<USER_REQUEST> Read it </USER_REQUEST>hidden"),
        dict(
            type="PLANNER_RESPONSE", thinking="private", tool_calls=[dict(name="read_file", args={"Path": '"sample"'})]
        ),
        dict(type="GENERIC", content="raw result"),
        dict(type="PLANNER_RESPONSE", content="Done", thinking="hidden"),
        dict(type="ERROR", content="Try again"),
    ]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    reader = Transcripts()
    key = load_runtimes(None)["antigravity"].config.transcript
    result = reader.conversation("sample", str(path), 0, 10, key)
    assert result.thread == cid
    assert [(item.kind, item.text) for item in result.items] == [
        ("prompt", "Read it"),
        ("tool", "sample"),
        ("reply", "Done"),
        ("result", "Try again"),
    ]
    assert result.items[-1].status == "error"
    page = reader.conversation("sample", str(path), result.items[0].seq, 2, key)
    assert page.items == result.items[1:3]
    assert reader.window("sample", str(path), result.items[1].seq, 2, key).items == page.items
    assert reader.poll({"sample": str(path)}) == {}


def test_upgrade_local_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / ".gemini/config/hooks.json"
    config.parent.mkdir(parents=True)
    other = {"first": {"command": "echo }"}, "last": {}}
    config.write_text(json.dumps({"first": other["first"], file_events.TAG: {"old": True}, "last": {}}))
    state = tmp_path / "local state"
    monkeypatch.setattr(file_events.install, "stable_python", lambda: "/opt/example/bin/python")
    file_events.configure(False, state)
    data = json.loads(config.read_text())
    entry = data.pop(file_events.TAG)
    assert list(data.items()) == list(other.items())
    copy = state / "hooks" / file_events.EVENT_COPY
    assert shlex.split(entry["Stop"][0]["command"]) == ["/opt/example/bin/python", "-I", "-S", str(copy)]
    assert copy.read_bytes() == Path(agy_event.__file__).read_bytes()
    copy.write_text("old")
    copy.chmod(0o644)
    file_events.configure(False, state)
    assert copy.stat().st_mode & 0o777 == 0o600
    assert copy.read_bytes() == Path(agy_event.__file__).read_bytes()
    file_events.configure(True, state)
    assert json.loads(config.read_text()) == other


def test_event_limits_and_partial_write(tmp_path: Path) -> None:
    path = tmp_path / "sample.events"
    stop = b'{"event":"Stop"}\n'
    # The tail of an oversized line can itself look like a valid event.
    path.write_bytes(b"x" * file_events.TICK_BYTES + stop + stop + stop[:-1])
    offset, events = file_events.read_events(path, 0)
    assert (offset, events) == (file_events.TICK_BYTES, [])
    offset, events = file_events.read_events(path, offset)
    assert [e.hook_event_name for e in events] == ["Stop"]
    assert offset == file_events.TICK_BYTES + 2 * len(stop)
    with path.open("ab") as f:
        f.write(b"\n")
    offset, events = file_events.read_events(path, offset)
    assert [e.hook_event_name for e in events] == ["Stop"]
    assert offset == path.stat().st_size


def test_refuse_lossy_hook_update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / ".gemini/config/hooks.json"
    config.parent.mkdir(parents=True)
    original = '{"keep":{"command":"echo }"}}'
    config.write_text(original)
    # JSON would silently turn an integer key into a string.
    monkeypatch.setattr(file_events, "_entry", lambda copy: {1: "invalid"})
    with pytest.raises(ValueError, match="unexpected change"):
        file_events.configure(False, tmp_path)
    assert config.read_text() == original
    assert not (tmp_path / "hooks" / file_events.EVENT_COPY).exists()
