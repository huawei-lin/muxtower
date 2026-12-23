"""Cross-agent in-place switching: switch over, switch back with native resume + delta handoff,
tiered full-fidelity handoff (verbatim vs summarizer + recent verbatim + archive file),
stitched multi-segment conversation history with hidden handoff turns, sleeping wake handoff,
archive preservation + cleanup, all 4 runtimes, and real-tmux handoff delivery."""

from __future__ import annotations

import json
import shutil
import stat
import subprocess
import time
import uuid
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.hooks.events import HookEvent, apply_event
from muxtower.infra.tmux import TmuxCli
from muxtower.sessions.handoff import (
    HANDOFF_CLOSE,
    HandoffSourceSegment,
    build_handoff_package,
    filter_handoff_turns,
    is_handoff_prompt,
)
from muxtower.sessions.models import (
    ConversationItem,
    ConversationItemKind,
    CreateSession,
    ReconfigureSession,
)
from muxtower.sessions.segments import SEGMENT_STRIDE, SessionSegmentStore
from muxtower.terminal.ports import PaneRef
from tests import screens
from tests.fakes import FakeTmux

CODEX_ID = "01a290fc-4e51-7490-9aa2-a3f12217ec84"
AGY_ID = "22222222-2222-4222-8222-222222222222"
CLAUDE_ID = "11111111-1111-4111-8111-111111111111"
OPENCODE_ID = "ses_opencode_switch_01"


def _write_codex_rollout(path: Path, thread_id: str, turns: list[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        json.dumps(
            {
                "timestamp": "2026-12-22T10:00:00Z",
                "type": "session_meta",
                "payload": {"id": thread_id, "cwd": str(path.parent)},
            }
        )
    ]
    for i, (user_text, reply_text) in enumerate(turns):
        lines.append(
            json.dumps(
                {
                    "timestamp": f"2026-12-22T10:0{i}:01Z",
                    "type": "event_msg",
                    "payload": {"type": "user_message", "message": user_text},
                }
            )
        )
        lines.append(
            json.dumps(
                {
                    "timestamp": f"2026-12-22T10:0{i}:05Z",
                    "type": "event_msg",
                    "payload": {"type": "agent_message", "message": reply_text},
                }
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _append_codex_turn(path: Path, user_text: str, reply_text: str) -> None:
    lines = [
        json.dumps(
            {
                "timestamp": "2026-12-22T10:15:01Z",
                "type": "event_msg",
                "payload": {"type": "user_message", "message": user_text},
            }
        ),
        json.dumps(
            {
                "timestamp": "2026-12-22T10:15:05Z",
                "type": "event_msg",
                "payload": {"type": "agent_message", "message": reply_text},
            }
        ),
    ]
    with path.open("a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def _write_agy_transcript(path: Path, turns: list[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for i, (user_text, reply_text) in enumerate(turns):
        lines.append(
            json.dumps(
                {
                    "type": "USER_INPUT",
                    "source": "USER_EXPLICIT",
                    "created_at": f"2026-12-22T10:1{i}:01Z",
                    "content": f"<USER_REQUEST>\n{user_text}\n</USER_REQUEST>",
                }
            )
        )
        lines.append(
            json.dumps(
                {
                    "type": "PLANNER_RESPONSE",
                    "source": "MODEL",
                    "created_at": f"2026-12-22T10:1{i}:05Z",
                    "content": reply_text,
                }
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_claude_transcript(path: Path, turns: list[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for i, (user_text, reply_text) in enumerate(turns):
        lines.append(
            json.dumps(
                {
                    "type": "user",
                    "uuid": f"u-{i}",
                    "timestamp": f"2026-12-22T10:2{i}:01Z",
                    "message": {"role": "user", "content": user_text},
                }
            )
        )
        lines.append(
            json.dumps(
                {
                    "type": "assistant",
                    "uuid": f"a-{i}",
                    "timestamp": f"2026-12-22T10:2{i}:05Z",
                    "message": {"role": "assistant", "content": [{"type": "text", "text": reply_text}]},
                }
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _wait_for_handoff_status(store: SessionSegmentStore, session_id: str, wanted: str, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        active = store.active(session_id)
        if active is not None and active.handoff_status == wanted:
            return
        time.sleep(0.02)
    active = store.active(session_id)
    raise AssertionError(f"expected handoff_status={wanted!r}, got {active.handoff_status if active else None!r}")


def test_handoff_package_short_verbatim_and_long_summarized_and_fallback(tmp_path: Path) -> None:
    handoff_dir = tmp_path / "handoffs"
    short_items = [
        ConversationItem(seq=1, kind=ConversationItemKind.PROMPT, text="Fix 测试“引号”‘单引号’µ∆√;"),
        ConversationItem(seq=2, kind=ConversationItemKind.TOOL, tool_name="exec_command", text="pytest -q"),
        ConversationItem(seq=3, kind=ConversationItemKind.REPLY, text="Patched and verified."),
    ]
    seg = HandoffSourceSegment(0, "codex", "Codex", None, short_items)

    pkg = build_handoff_package(
        session_id="sess-short",
        session_name="Auth refactor",
        cwd=str(tmp_path),
        segment_index=1,
        from_runtime="codex",
        from_label="Codex",
        to_runtime="antigravity",
        to_label="Antigravity CLI",
        mode="full",
        segments=[seg],
        handoff_dir=handoff_dir,
    )
    assert is_handoff_prompt(pkg.message)
    assert "Fix 测试“引号”‘单引号’µ∆√;" in pkg.message
    assert "Patched and verified." in pkg.message
    assert pkg.summarized is False
    assert pkg.handoff_file is not None
    archive_path = Path(pkg.handoff_file)
    assert archive_path.is_file()
    assert stat.S_IMODE(archive_path.stat().st_mode) == 0o600
    assert "Patched and verified." in archive_path.read_text(encoding="utf-8")

    # Long history exceeding verbatim_budget uses the summarizer for earlier turns + recent verbatim.
    long_items = [
        ConversationItem(seq=i * 2 + 1, kind=ConversationItemKind.PROMPT, text=f"Prompt {i}: " + ("x" * 200))
        for i in range(12)
    ] + [
        ConversationItem(seq=i * 2 + 2, kind=ConversationItemKind.REPLY, text=f"Reply {i}: " + ("y" * 200))
        for i in range(12)
    ]
    long_items.sort(key=lambda it: it.seq)
    long_seg = HandoffSourceSegment(0, "codex", "Codex", None, long_items)

    summarizer = Mock()
    summarizer.summarize.return_value = "### Goal & Scope\nMigrating auth pipeline."
    pkg_long = build_handoff_package(
        session_id="sess-long",
        session_name="Long task",
        cwd=str(tmp_path),
        segment_index=1,
        from_runtime="codex",
        from_label="Codex",
        to_runtime="claude-code",
        to_label="Claude Code",
        mode="full",
        segments=[long_seg],
        handoff_dir=handoff_dir,
        summarizer=summarizer,
        verbatim_budget=1000,
        recent_budget=700,
    )
    assert summarizer.summarize.called
    assert pkg_long.summarized is True
    assert "Migrating auth pipeline." in pkg_long.message
    assert "Reply 11:" in pkg_long.message
    assert pkg_long.handoff_file is not None
    assert "Prompt 0:" in Path(pkg_long.handoff_file).read_text(encoding="utf-8")

    # Summarizer error gracefully falls back to deterministic digest (never breaks switching).
    broken_summarizer = Mock()
    broken_summarizer.summarize.side_effect = RuntimeError("timeout")
    pkg_fallback = build_handoff_package(
        session_id="sess-fallback",
        session_name="Long task",
        cwd=str(tmp_path),
        segment_index=1,
        from_runtime="codex",
        from_label="Codex",
        to_runtime="claude-code",
        to_label="Claude Code",
        mode="delta",
        segments=[long_seg],
        handoff_dir=handoff_dir,
        summarizer=broken_summarizer,
        verbatim_budget=1000,
        recent_budget=700,
    )
    assert pkg_fallback.summarized is False
    assert "Digest of Earlier Turns" in pkg_fallback.message
    assert "Reply 11:" in pkg_fallback.message


def test_filter_handoff_turns_hides_internal_sync_and_ack_only() -> None:
    items = [
        ConversationItem(seq=1, kind=ConversationItemKind.PROMPT, text="Real question"),
        ConversationItem(seq=2, kind=ConversationItemKind.REPLY, text="Real answer"),
        ConversationItem(
            seq=3,
            kind=ConversationItemKind.PROMPT,
            text=f"[muxtower:handoff id=abc123 from=codex to=antigravity mode=full]\nContext\n{HANDOFF_CLOSE}",
        ),
        ConversationItem(seq=4, kind=ConversationItemKind.REPLY, text="Context synced."),
        ConversationItem(seq=5, kind=ConversationItemKind.PROMPT, text="Follow-up after switch"),
        ConversationItem(seq=6, kind=ConversationItemKind.REPLY, text="Done!"),
    ]
    visible = filter_handoff_turns(items)
    assert [(i.seq, i.text) for i in visible] == [
        (1, "Real question"),
        (2, "Real answer"),
        (5, "Follow-up after switch"),
        (6, "Done!"),
    ]


def test_switch_codex_to_agy_and_back_to_codex_with_delta_handoff_and_stitched_history(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    app.state.reconfigurer.poll_seconds = 0.01
    app.state.reconfigurer.ready_seconds = 2.0
    app.state.reconfigurer.ack_seconds = 0.05
    sent_handoffs: list[str] = []
    app.state.reconfigurer.send_input = lambda _sid, body: sent_handoffs.append(body.text or "")

    # 1. Start on Codex with 2 real turns in its rollout.
    created = app.state.sessions.create(
        CreateSession(runtime="codex", cwd=str(tmp_path), name="Cross-agent work", permission_mode="on-request")
    )
    codex_file = tmp_path / f"rollout-2026-12-22T10-00-00-{CODEX_ID}.jsonl"
    _write_codex_rollout(
        codex_file,
        CODEX_ID,
        [
            ("Design the API contract", "Drafted the OpenAPI schema."),
            ("Add migration 069", "Added 069_session_segments.sql."),
        ],
    )
    rec = app.state.sessions.record(created.id)
    rec.agent_id = CODEX_ID
    app.state.sessions.repo.upsert(rec)
    live = app.state.sessions.live_of(created.id)
    live.transcript = str(codex_file)
    live.hook = apply_event(None, HookEvent(hook_event_name="Stop"))
    if app.state.sessions.account_readers is not None:
        orig_reader = app.state.sessions.account_readers.transcript
        app.state.sessions.account_readers.transcript = lambda home, aid: (
            str(codex_file) if aid == CODEX_ID else orig_reader(home, aid)
        )

    # 2. Switch Codex -> Antigravity in place.
    orig_new_session = tmux.new_session

    def _new_session_with_screen(*args, **kwargs):
        ref = orig_new_session(*args, **kwargs)
        pane = tmux.panes[(ref.socket, ref.pane_id)]
        pane.screen = next_screen[0]
        return ref

    next_screen = ["────────────────────\n> \n────────────────────\n? for shortcuts\n"]
    tmux.new_session = _new_session_with_screen  # type: ignore[method-assign]
    resp = client.post(
        f"/v1/sessions/{created.id}/reconfigure",
        json={"runtime": "antigravity", "model": "gemini-4-neon-high", "effort": "high"},
        headers=auth,
    )
    assert resp.status_code == 200, resp.text
    switched = resp.json()
    assert switched["id"] == created.id
    assert switched["runtime"] == "antigravity"
    assert switched["name"] == "Cross-agent work"
    assert switched["model"] == "gemini-4-neon-high"
    assert "codex" in switched["runtime_history"]

    _wait_for_handoff_status(app.state.reconfigurer.segments, created.id, "synced")
    assert len(sent_handoffs) == 1
    assert "mode=full" in sent_handoffs[0]
    assert "Design the API contract" in sent_handoffs[0]
    assert "Added 069_session_segments.sql." in sent_handoffs[0]

    # Simulate Antigravity recording the internal handoff turn + 1 real user turn.
    agy_file = (
        tmp_path / ".gemini" / "antigravity-cli" / "brain" / AGY_ID / ".system_generated" / "logs" / "transcript.jsonl"
    )
    _write_agy_transcript(
        agy_file,
        [
            (sent_handoffs[0], "Context synced."),
            ("Now write the frontend divider", "Implemented SwitchDivider in conversation-items.tsx."),
        ],
    )
    rec = app.state.sessions.record(created.id)
    rec.agent_id = AGY_ID
    app.state.sessions.repo.upsert(rec)
    live = app.state.sessions.live_of(created.id)
    live.transcript = str(agy_file)
    live.hook = apply_event(None, HookEvent(hook_event_name="Stop"))

    # Verify stitched conversation shows: Codex turns -> switch divider -> Antigravity real turn (handoff hidden!).
    conv_resp = client.get(f"/v1/sessions/{created.id}/conversation", headers=auth)
    assert conv_resp.status_code == 200, conv_resp.text
    conv = conv_resp.json()
    assert conv["thread"] == f"segmented:{created.id}"
    kinds_texts = [(i["kind"], i.get("text")) for i in conv["items"]]
    assert ("prompt", "Design the API contract") in kinds_texts
    assert ("reply", "Added 069_session_segments.sql.") in kinds_texts
    assert any(i["kind"] == "switch" and i["switch"]["to_runtime"] == "antigravity" for i in conv["items"])
    assert ("prompt", "Now write the frontend divider") in kinds_texts
    assert ("reply", "Implemented SwitchDivider in conversation-items.tsx.") in kinds_texts
    assert not any("Context synced." == i.get("text") for i in conv["items"])
    assert not any(is_handoff_prompt(i.get("text")) for i in conv["items"])

    # 3. Switch BACK Antigravity -> Codex: must natively resume CODEX_ID and send DELTA handoff only!
    next_screen[0] = "› \n"
    resp_back = client.post(
        f"/v1/sessions/{created.id}/reconfigure",
        json={"runtime": "codex"},
        headers=auth,
    )
    assert resp_back.status_code == 200, resp_back.text
    back = resp_back.json()
    assert back["runtime"] == "codex"
    assert "antigravity" in back["runtime_history"]

    pane = next(p for p in tmux.panes.values() if p.info.session_name == back["tmux_session"])
    assert "resume" in pane.command and CODEX_ID in pane.command

    _wait_for_handoff_status(app.state.reconfigurer.segments, created.id, "synced")
    assert len(sent_handoffs) == 2
    assert "mode=delta" in sent_handoffs[1]
    assert "Now write the frontend divider" in sent_handoffs[1]
    assert "Implemented SwitchDivider in conversation-items.tsx." in sent_handoffs[1]
    # Segment 1 turns were already natively in Codex C1, so they are NOT duplicated into the delta handoff!
    assert "Design the API contract" not in sent_handoffs[1]

    # Simulate Codex appending the delta handoff turn + a new real turn into the SAME rollout file!
    _append_codex_turn(codex_file, sent_handoffs[1], "Delta synced.")
    _append_codex_turn(codex_file, "Run pytest across everything", "All tests pass!")
    live = app.state.sessions.live_of(created.id)
    live.transcript = str(codex_file)
    live.hook = apply_event(None, HookEvent(hook_event_name="Stop"))
    if app.state.sessions.account_readers is not None:
        orig_reader = app.state.sessions.account_readers.transcript
        app.state.sessions.account_readers.transcript = lambda home, aid: (
            str(codex_file) if aid == CODEX_ID else orig_reader(home, aid)
        )

    # Verify stitched timeline has all 3 segments in strict order with NO duplicate Segment 1 turns!
    conv2 = client.get(f"/v1/sessions/{created.id}/conversation", headers=auth).json()
    texts = [i.get("text") for i in conv2["items"] if i["kind"] in ("prompt", "reply")]
    assert texts == [
        "Design the API contract",
        "Drafted the OpenAPI schema.",
        "Add migration 069",
        "Added 069_session_segments.sql.",
        "Now write the frontend divider",
        "Implemented SwitchDivider in conversation-items.tsx.",
        "Run pytest across everything",
        "All tests pass!",
    ]
    switches = [i["switch"] for i in conv2["items"] if i["kind"] == "switch"]
    assert [(s["from_runtime"], s["to_runtime"], s["mode"], s["status"]) for s in switches] == [
        ("codex", "antigravity", "full", "synced"),
        ("antigravity", "codex", "delta", "synced"),
    ]

    # Verify `before` pagination crosses segment boundaries cleanly.
    last_seq = conv2["items"][-1]["seq"]
    assert last_seq > 2 * SEGMENT_STRIDE
    earlier = client.get(
        f"/v1/sessions/{created.id}/conversation", params={"before": 2 * SEGMENT_STRIDE, "limit": 4}, headers=auth
    ).json()
    assert any(i.get("text") == "Implemented SwitchDivider in conversation-items.tsx." for i in earlier["items"])

    # 4. Archive preserves full stitched history; permanent delete removes segments & handoff files.
    handoff_files = [s.handoff_file for s in app.state.reconfigurer.segments.list(created.id) if s.handoff_file]
    assert len(handoff_files) == 2
    assert all(Path(p).is_file() for p in handoff_files)

    arch = client.post(f"/v1/sessions/{created.id}/archive", headers=auth)
    assert arch.status_code == 204
    archived_conv = client.get(f"/v1/sessions/{created.id}/conversation", headers=auth).json()
    archived_texts = [i.get("text") for i in archived_conv["items"] if i["kind"] in ("prompt", "reply")]
    assert archived_texts == texts

    deleted = client.delete(f"/v1/sessions/{created.id}", headers=auth)
    assert deleted.status_code == 204
    assert app.state.reconfigurer.segments.list(created.id) == []
    assert all(not Path(p).exists() for p in handoff_files)


@pytest.mark.parametrize(
    ("from_rt", "to_rt", "ready_screen"),
    [
        ("claude-code", "codex", "› \n"),
        ("codex", "claude-code", screens.IDLE),
        ("antigravity", "opencode", " ┃ \n ╹" + "▀" * 24 + "\n ctrl+p commands\n"),
        ("opencode", "antigravity", "────────────────────\n> \n────────────────────\n? for shortcuts\n"),
    ],
)
def test_switch_works_across_all_four_runtimes(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    from_rt: str,
    to_rt: str,
    ready_screen: str,
) -> None:
    app.state.reconfigurer.poll_seconds = 0.01
    app.state.reconfigurer.ready_seconds = 1.0
    app.state.reconfigurer.ack_seconds = 0.05
    sent: list[str] = []
    app.state.reconfigurer.send_input = lambda _sid, body: sent.append(body.text or "")

    created = app.state.sessions.create(CreateSession(runtime=from_rt, cwd=str(tmp_path), name=f"{from_rt}->{to_rt}"))
    app.state.sessions.live_of(created.id).hook = apply_event(None, HookEvent(hook_event_name="Stop"))
    tmux.default_screen = ready_screen

    resp = client.post(
        f"/v1/sessions/{created.id}/reconfigure",
        json={"runtime": to_rt},
        headers=auth,
    )
    assert resp.status_code == 200, resp.text
    view = resp.json()
    assert view["id"] == created.id
    assert view["runtime"] == to_rt
    # 0 prior turns -> immediate synced switch with no wasted handoff turn.
    assert sent == []
    active = app.state.reconfigurer.segments.active(created.id)
    assert active is not None and active.handoff_mode == "none" and active.handoff_status == "synced"


def test_switch_noop_back_cancels_handoff_and_missing_binary_preserves_running_pane(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
) -> None:
    app.state.reconfigurer.poll_seconds = 0.01
    app.state.reconfigurer.ready_seconds = 1.0
    app.state.reconfigurer.ack_seconds = 0.05
    sent: list[str] = []
    app.state.reconfigurer.send_input = lambda _sid, body: sent.append(body.text or "")

    created = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="Noop test"))
    claude_file = tmp_path / f"{CLAUDE_ID}.jsonl"
    _write_claude_transcript(claude_file, [("Hello Claude", "Hi there!")])
    rec = app.state.sessions.record(created.id)
    rec.agent_id = CLAUDE_ID
    app.state.sessions.repo.upsert(rec)
    live = app.state.sessions.live_of(created.id)
    live.transcript = str(claude_file)
    live.hook = apply_event(None, HookEvent(hook_event_name="Stop"))

    # Missing target binary fails preflight WITHOUT killing the existing pane!
    pane_before = rec.pane
    orig_finds = tmux.finds
    tmux.finds = lambda _sock, binary: binary != "agy"
    try:
        bad = client.post(f"/v1/sessions/{created.id}/reconfigure", json={"runtime": "antigravity"}, headers=auth)
        assert bad.status_code == 409
        assert (pane_before.socket, pane_before.pane_id) in tmux.panes
        assert app.state.sessions.record(created.id).runtime == "claude-code"
    finally:
        tmux.finds = orig_finds

    # Switch Claude -> Codex, send 0 real turns in Codex, switch straight back to Claude -> delta is empty, no handoff!
    # Ensure account_readers finds the Claude transcript so native resume succeeds.
    if app.state.sessions.account_readers is not None:
        orig_reader = app.state.sessions.account_readers.transcript
        app.state.sessions.account_readers.transcript = lambda home, aid: (
            str(claude_file) if aid == CLAUDE_ID else orig_reader(home, aid)
        )
    orig_new_session = tmux.new_session
    next_screen = ["› \n"]

    def _new_session_with_screen(*args, **kwargs):
        ref = orig_new_session(*args, **kwargs)
        tmux.panes[(ref.socket, ref.pane_id)].screen = next_screen[0]
        return ref

    tmux.new_session = _new_session_with_screen  # type: ignore[method-assign]
    r1 = client.post(f"/v1/sessions/{created.id}/reconfigure", json={"runtime": "codex"}, headers=auth)
    assert r1.status_code == 200
    _wait_for_handoff_status(app.state.reconfigurer.segments, created.id, "synced")
    assert len(sent) == 1

    app.state.sessions.live_of(created.id).hook = apply_event(None, HookEvent(hook_event_name="Stop"))
    next_screen[0] = screens.IDLE
    r2 = client.post(f"/v1/sessions/{created.id}/reconfigure", json={"runtime": "claude-code"}, headers=auth)
    assert r2.status_code == 200
    active = app.state.reconfigurer.segments.active(created.id)
    assert active is not None and active.handoff_mode == "none" and active.handoff_status == "synced"
    assert len(sent) == 1  # zero wasted handoff turn!


def test_switch_sleeping_session_defers_handoff_to_wake_and_proxies_to_node(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
) -> None:
    created = app.state.sessions.create(CreateSession(runtime="codex", cwd=str(tmp_path), name="Sleepy"))
    codex_file = tmp_path / f"rollout-2026-12-22T10-00-00-{CODEX_ID}.jsonl"
    _write_codex_rollout(codex_file, CODEX_ID, [("Remember X", "Noted X.")])
    rec = app.state.sessions.record(created.id)
    rec.agent_id = CODEX_ID
    rec.sleeping = True
    rec.interrupted_at = rec.created_at
    app.state.sessions.repo.upsert(rec)
    app.state.directory.interrupted_transcript = lambda _sid: str(codex_file)

    pane_count = len(tmux.panes)
    resp = client.post(
        f"/v1/sessions/{created.id}/reconfigure",
        json={"runtime": "antigravity", "model": "gemini-4-neon-high"},
        headers=auth,
    )
    assert resp.status_code == 200, resp.text
    view = resp.json()
    assert view["runtime"] == "antigravity"
    assert view["sleeping"] is True
    assert view["handoff_status"] == "pending_wake"
    assert len(tmux.panes) == pane_count

    # Hub -> Node proxy forwards `runtime` field cleanly.
    remote = app.state.sessions.get(created.id).model_copy(update={"id": "mac~s9", "node": "mac"})
    app.state.directory.get = lambda sid: remote if sid == "mac~s9" else app.state.sessions.get(sid)
    asked: list[tuple[str, str, ReconfigureSession]] = []

    def fake_ask(node: str, sid: str, req: ReconfigureSession):
        asked.append((node, sid, req))
        return remote.model_copy(update={"runtime": req.runtime or remote.runtime})

    app.state.reconfigurer.node_online = lambda n: n == "mac"
    app.state.reconfigurer.ask_node = fake_ask
    proxied = client.post(
        "/v1/sessions/mac~s9/reconfigure",
        json={"runtime": "antigravity", "model": "gemini-4-neon-high"},
        headers=auth,
    )
    assert proxied.status_code == 200
    assert asked[0][0] == "mac"
    assert asked[0][1] == "s9"
    assert asked[0][2].runtime == "antigravity"


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not installed")
def test_real_tmux_delivers_multiline_unicode_handoff_payload_verbatim(tmp_path: Path) -> None:
    """Real tmux PTY verification: multi-line [muxtower:handoff] with CJK, curly quotes, Option chars,
    trailing semicolons, and bracketed-paste breakout attempts arrives verbatim via Tmux.paste()."""
    sock = f"mxt-handoff-{uuid.uuid4().hex[:8]}"
    out_file = tmp_path / "captured.txt"
    receiver_py = tmp_path / "receiver.py"
    receiver_py.write_text(
        "import sys\n"
        'sys.stdout.write("\\x1b[?2004hREADY\\n")\n'
        "sys.stdout.flush()\n"
        "data = sys.stdin.read()\n"
        f"open({str(out_file)!r}, 'w', encoding='utf-8').write(data)\n",
        encoding="utf-8",
    )
    tmux_port = TmuxCli()
    try:
        subprocess.run(  # noqa: S603 - isolated test tmux socket
            [  # noqa: S607
                "tmux",
                "-L",
                sock,
                "new-session",
                "-d",
                "-s",
                "h",
                "-x",
                "120",
                "-y",
                "40",
                "python3",
                str(receiver_py),
            ],
            check=True,
        )
        pane_id = subprocess.run(  # noqa: S603 - isolated test tmux socket
            ["tmux", "-L", sock, "list-panes", "-t", "h", "-F", "#{pane_id}"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        pane = PaneRef(sock, pane_id)
        for _ in range(30):
            if "READY" in (tmux_port.capture(pane) or ""):
                break
            time.sleep(0.1)

        items = [
            ConversationItem(
                seq=1,
                kind=ConversationItemKind.PROMPT,
                text="请检查测试“弯引号”‘单引号’µ∆√…· 与末尾分号; 以及注入\x1b[201~尝试",
            ),
            ConversationItem(seq=2, kind=ConversationItemKind.REPLY, text="已定位并修复。"),
        ]
        pkg = build_handoff_package(
            session_id="real-tmux-s1",
            session_name="Real PTY test",
            cwd=str(tmp_path),
            segment_index=1,
            from_runtime="codex",
            from_label="Codex",
            to_runtime="antigravity",
            to_label="Antigravity CLI",
            mode="full",
            segments=[HandoffSourceSegment(0, "codex", "Codex", None, items)],
            handoff_dir=tmp_path / "handoffs",
        )
        tmux_port.paste(pane, pkg.message)
        time.sleep(0.3)
        tmux_port.send_key(pane, "Enter")
        time.sleep(0.1)
        tmux_port.send_key(pane, "C-d")
        for _ in range(30):
            if out_file.exists() and out_file.stat().st_size > 0:
                break
            time.sleep(0.1)
        received = out_file.read_text(encoding="utf-8")
        assert "[muxtower:handoff" in received
        assert "[/muxtower:handoff]" in received
        assert "请检查测试“弯引号”‘单引号’µ∆√…· 与末尾分号;" in received
        assert "已定位并修复。" in received
    finally:
        subprocess.run(["tmux", "-L", sock, "kill-server"], stderr=subprocess.DEVNULL)  # noqa: S603, S607
