"""Codex queued async follow-up questions (`request_user_input_async`):
- screen detection above the composer (`Queued follow-up inputs / ? 1 question / shift+← to answer`),
- transcript enrichment (question text + clickable options + free-text questions),
- hook merging without flickering on ongoing BUSY tool hooks,
- safe answering (open via S-Left -> menu selection, or CJK-safe bracketed paste fallback),
- safe dismissal (never sending Escape on the main prompt, which would interrupt the running turn),
- and owner composer replies clearing the answered batch without holding or interrupting."""

import json
import time
from pathlib import Path

import pytest

from muxtower.approval.service import ApprovalService
from muxtower.infra.db import Database
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.live import HookState, ScreenState, merge
from muxtower.sessions.models import CreateSession
from muxtower.sessions.monitor import Monitor
from muxtower.sessions.repository import SqliteSessionRepository
from muxtower.sessions.service import SessionConfig, SessionService
from muxtower.sessions.transcript_questions import TranscriptQuestions
from muxtower.terminal.images import ImageDrop
from muxtower.terminal.models import SendInput
from muxtower.terminal.service import TerminalService
from tests.fakes import FakeTmux

CODEX = load_runtimes(None)["codex"]

QUEUED_SCREEN = """\
• Working (1m 20s • esc to interrupt)

• Queued follow-up inputs
  ? 1 question
    shift+← to answer

────────────────────────────────────────────────────────────────────────────
› Ask Codex to do anything
────────────────────────────────────────────────────────────────────────────
  GPT-6.3-Astra high · ~ · project
"""

EXPANDED_ASYNC_SCREEN = """\
• Working (1m 25s • esc to interrupt)

你调的是哪一层的采样数？如果手边有环境名和几组「采样数 → 成功率」，也可以一起发来。我先按宏观 Flow 分析。
› 1. planner_v4.py 的 NUM_SAMPLES（默认 256）
  2. L1 GradientSolver 的 num_samples
  3. 两个都调了

↑↓ choose · enter select · esc dismiss · type to continue
"""

WORKING_ONLY_SCREEN = """\
• Working (1m 26s • esc to interrupt)

────────────────────────────────────────────────────────────────────────────
› Ask Codex to do anything
────────────────────────────────────────────────────────────────────────────
  GPT-6.3-Astra high · ~ · project
"""


def _write_rollout(path: Path, lines: list[dict[str, object]]) -> None:
    path.write_text("\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n", encoding="utf-8")


def _sample_rollout_lines(
    call_id: str = "call_async_1",
    *,
    options: list[str] | None = None,
    title: str = "你调的是哪一层的采样数？如果手边有环境名和几组「采样数 → 成功率」，也可以一起发来。",
) -> list[dict[str, object]]:
    q: dict[str, object] = {"title": title}
    if options is not None:
        q["options"] = options
    return [
        {
            "timestamp": "2026-12-20T01:09:29.815Z",
            "type": "response_item",
            "payload": {
                "type": "function_call",
                "status": "completed",
                "name": "request_user_input_async",
                "arguments": json.dumps({"questions": [q]}, ensure_ascii=False),
                "call_id": call_id,
            },
        },
        {
            "timestamp": "2026-12-20T01:09:29.849Z",
            "type": "event_msg",
            "payload": {
                "type": "item_completed",
                "item": {
                    "type": "AgentMessage",
                    "id": call_id,
                    "content": [{"type": "Text", "text": title}],
                    "phase": "final_answer",
                    "delivery": "async",
                    "questions": [q],
                },
            },
        },
        {
            "timestamp": "2026-12-20T01:09:29.869Z",
            "type": "response_item",
            "payload": {
                "type": "function_call_output",
                "call_id": call_id,
                "output": '{"accepted":true}',
            },
        },
    ]


def test_codex_classifies_queued_async_question_above_composer() -> None:
    result = CODEX.classify(QUEUED_SCREEN)
    assert result.state == AgentState.NEEDS_ANSWER
    assert result.rule == "queued-question"
    assert result.above_prompt is True
    assert result.detail == "1 question"
    assert result.menu is None
    assert [step.key for step in CODEX.open_keys(result.rule)] == ["S-Left"]


def test_codex_classifies_plural_and_queued_messages_with_question() -> None:
    screen = """\
• Working (42s • esc to interrupt)

• Queued follow-up inputs
  ↳ Check the benchmark numbers too
  ? 2 questions
    alt+q to answer

────────────────────────────────────────────
› Ask Codex to do anything
────────────────────────────────────────────
"""
    result = CODEX.classify(screen)
    assert result.state == AgentState.NEEDS_ANSWER
    assert result.rule == "queued-question"
    assert result.above_prompt is True
    assert result.detail == "2 questions"


def test_codex_does_not_false_trigger_on_quoted_queued_question_in_reply() -> None:
    quoted = """\
Here is the exact text from your screenshot:

• Queued follow-up inputs
  ? 1 question
    shift+← to answer

That banner only appears while a turn is active, and I have now fixed it.

────────────────────────────────────────────
› Ask Codex to do anything
────────────────────────────────────────────
"""
    result = CODEX.classify(quoted)
    assert result.state == AgentState.IDLE
    assert result.rule is None


def test_codex_classifies_expanded_async_question_pane() -> None:
    result = CODEX.classify(EXPANDED_ASYNC_SCREEN)
    assert result.state == AgentState.NEEDS_ANSWER
    assert result.rule == "async-question"
    assert result.above_prompt is False
    assert [o.label for o in result.options] == [
        "planner_v4.py 的 NUM_SAMPLES（默认 256）",
        "L1 GradientSolver 的 num_samples",
        "两个都调了",
    ]


def test_transcript_questions_reads_dedupes_caches_and_clears(tmp_path: Path) -> None:
    rollout = tmp_path / "rollout-2026-12-19T17-06-23-01a290fc-4e51-7490-9aa2-a3f12217ec84.jsonl"
    opts = ["planner_v4.py 的 NUM_SAMPLES（默认 256）", "L1 GradientSolver 的 num_samples", "两个都调了"]
    _write_rollout(rollout, _sample_rollout_lines("call_1", options=opts))

    reader = TranscriptQuestions()
    batch = reader.latest(str(rollout))
    assert batch is not None
    assert batch.id == "call_1"
    assert len(batch.questions) == 1
    assert batch.questions[0].question.startswith("你调的是哪一层的采样数？")
    assert [o.label for o in batch.questions[0].options] == opts
    assert reader.reads == 1

    # Unchanged file: cached, no second disk read.
    assert reader.latest(str(rollout)) == batch
    assert reader.reads == 1

    # Turn end clears unanswered async questions.
    with rollout.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "event_msg", "payload": {"type": "task_complete"}}) + "\n")
    assert reader.latest(str(rollout)) is None
    assert reader.reads == 2


def _asked(call_id: str, title: str) -> dict[str, object]:
    """As Codex 0.179.0 writes an async question."""
    questions = [{"title": title, "options": ["Yes", "No"]}]
    item = {"type": "AgentMessage", "id": call_id, "delivery": "async", "questions": questions}
    return {"type": "event_msg", "payload": {"type": "item_completed", "item": item}}


def _wrote(*content: dict[str, object]) -> dict[str, object]:
    """As Codex 0.179.0 writes a message the owner sent while it works."""
    item = {"type": "UserMessage", "id": "01a2bb46", "content": list(content)}
    return {"type": "event_msg", "payload": {"type": "item_completed", "item": item}}


@pytest.mark.parametrize(
    "reply",
    [
        _wrote({"type": "text", "text": "可以用 “cloudflare” 👩‍💻\n/model;", "text_elements": []}),
        _wrote({"type": "local_image", "path": "a.png"}),  # no words at all
        {"type": "event_msg", "payload": {"type": "user_message", "message": "use cloudflare"}},  # older versions
    ],
)
@pytest.mark.parametrize("at_once", [True, False])
def test_any_message_skips_the_questions_asked_before_it(
    tmp_path: Path, reply: dict[str, object], at_once: bool
) -> None:
    """Codex drops its queued questions as a message goes in, in the middle of a turn too: seen on 0.179.0, whose
    queue then says "1 question" for the next. Kept, they piled up under every new one through a long turn."""
    rollout = tmp_path / "rollout.jsonl"
    reader = TranscriptQuestions()
    lines = [_asked("call_1", "One?"), _asked("call_2", "Two?"), reply, _asked("call_3", "Three?")]
    seen: list[list[str]] = []
    for n in [len(lines)] if at_once else range(1, len(lines) + 1):  # first read whole, or as it grows
        rollout.write_text("".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines[:n]), encoding="utf-8")
        batch = reader.latest(str(rollout))
        seen.append([q.question for q in batch.questions] if batch else [])
    assert seen == ([["Three?"]] if at_once else [["One?"], ["One?", "Two?"], [], ["Three?"]])


def test_merge_keeps_queued_question_alive_during_busy_hooks_and_enriches(tmp_path: Path) -> None:
    rollout = tmp_path / "rollout.jsonl"
    opts = ["Option A", "Option B"]
    _write_rollout(rollout, _sample_rollout_lines("call_q1", options=opts, title="Which layer?"))
    batch = TranscriptQuestions().latest(str(rollout))
    assert batch is not None

    now = time.monotonic()
    screen = ScreenState(CODEX.classify(QUEUED_SCREEN), QUEUED_SCREEN, since=now - 5.0)
    # Codex keeps firing PreToolUse/PostToolUse hooks (BUSY) after the queued question appeared.
    busy_hook = HookState(state=AgentState.BUSY, at=now - 0.1)
    eff = merge(busy_hook, screen, now, async_questions=batch)
    assert eff.state == AgentState.NEEDS_ANSWER
    assert eff.pending is not None
    assert eff.pending.tool_name == "request_user_input_async"
    assert eff.pending.detail == "Which layer?"
    assert len(eff.pending.questions) == 1
    assert [o.label for o in eff.pending.questions[0].options] == opts

    # Dismissing/answering that call_id returns to BUSY even while the banner lingers on screen.
    eff_dismissed = merge(busy_hook, screen, now, async_questions=batch, dismissed_async_id="call_q1")
    assert eff_dismissed.state == AgentState.BUSY
    assert eff_dismissed.pending is None

    # A Stop hook after the banner appeared clears it cleanly.
    idle_hook = HookState(state=AgentState.IDLE, at=now - 0.1)
    eff_idle = merge(idle_hook, screen, now, async_questions=batch)
    assert eff_idle.state == AgentState.IDLE


def test_merge_handles_free_text_async_question_without_options(tmp_path: Path) -> None:
    rollout = tmp_path / "rollout.jsonl"
    _write_rollout(rollout, _sample_rollout_lines("call_free", options=None, title="Paste your metric log?"))
    batch = TranscriptQuestions().latest(str(rollout))
    now = time.monotonic()
    screen = ScreenState(CODEX.classify(QUEUED_SCREEN), QUEUED_SCREEN, since=now)
    eff = merge(None, screen, now, async_questions=batch)
    assert eff.state == AgentState.NEEDS_ANSWER
    assert eff.pending is not None
    assert eff.pending.detail == "Paste your metric log?"
    assert eff.pending.questions == []
    assert eff.pending.note == "Type your answer in the message box and send."


def _setup_codex_session(tmp_path: Path, tmux: FakeTmux):
    db = Database(tmp_path / "muxtower.db")
    db.migrate()
    cfg = SessionConfig("muxtower", [], "http://127.0.0.1:8731", tmp_path)
    runtimes = load_runtimes(None)
    sessions = SessionService(SqliteSessionRepository(db), tmux, runtimes, cfg)
    monitor = Monitor(sessions)
    from muxtower.attachments.store import AttachmentStore

    terminal = TerminalService(
        sessions, monitor, ImageDrop(tmp_path / "img"), AttachmentStore(tmp_path / "att", lambda: 1024 * 1024)
    )
    approvals = ApprovalService(sessions, monitor.guarded)
    directory = SessionDirectory(sessions, terminal, approvals, [])
    created = sessions.create(CreateSession(runtime="codex", cwd=str(tmp_path), name="codex-test"))
    return created.id, sessions, monitor, approvals, directory


def test_approve_opens_async_question_menu_and_selects_option(tmp_path: Path, monkeypatch) -> None:
    tmux = FakeTmux()
    sid, sessions, monitor, approvals, _ = _setup_codex_session(tmp_path, tmux)
    pane = sessions.record(sid).pane
    opts = ["planner_v4.py 的 NUM_SAMPLES（默认 256）", "L1 GradientSolver 的 num_samples", "两个都调了"]
    rollout = tmp_path / "rollout-test.jsonl"
    _write_rollout(rollout, _sample_rollout_lines("call_menu", options=opts))
    live = sessions.live_of(sid)
    live.transcript = str(rollout)
    tmux.pane(pane).screen = QUEUED_SCREEN
    monitor.tick()

    view = sessions.get(sid)
    assert view.state == AgentState.NEEDS_ANSWER
    assert view.pending is not None
    assert [o.label for o in view.pending.questions[0].options] == opts

    # Simulate Codex TUI opening the async question pane when S-Left is sent.
    orig_send_key = tmux.send_key

    def on_key(ref, key: str) -> None:
        orig_send_key(ref, key)
        if key == "S-Left":
            tmux.pane(ref).screen = EXPANDED_ASYNC_SCREEN
        elif key == "Enter":
            tmux.pane(ref).screen = WORKING_ONLY_SCREEN

    monkeypatch.setattr(tmux, "send_key", on_key)
    approvals.approve(sid, None, answers=[["L1 GradientSolver 的 num_samples"]])

    # Opened via S-Left, moved Down once (option 2), confirmed with Enter.
    assert tmux.pane(pane).sent == [("key", "S-Left"), ("key", "Down"), ("key", "Enter")]
    assert sessions.get(sid).state == AgentState.BUSY


def test_approve_falls_back_to_cjk_bracketed_paste_when_shortcut_does_not_open(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("muxtower.approval.service.OPEN_WAIT_SECONDS", 0.05)
    monkeypatch.setattr("muxtower.approval.service.OPEN_POLL_SECONDS", 0.01)
    monkeypatch.setattr("muxtower.approval.service.PASTE_ENTER_SECONDS", 0.0)
    tmux = FakeTmux()
    sid, sessions, monitor, approvals, _ = _setup_codex_session(tmp_path, tmux)
    pane = sessions.record(sid).pane
    opts = ["planner_v4.py 的 NUM_SAMPLES（默认 256）", "两个都调了"]
    rollout = tmp_path / "rollout-fallback.jsonl"
    _write_rollout(rollout, _sample_rollout_lines("call_paste", options=opts))
    sessions.live_of(sid).transcript = str(rollout)
    tmux.pane(pane).screen = QUEUED_SCREEN
    monitor.tick()

    approvals.approve(sid, None, answers=[["planner_v4.py 的 NUM_SAMPLES（默认 256）"]])

    assert tmux.pane(pane).sent == [
        ("key", "S-Left"),
        ("paste", "planner_v4.py 的 NUM_SAMPLES（默认 256）"),
        ("key", "Enter"),
    ]
    assert sessions.get(sid).state == AgentState.BUSY


def test_deny_never_sends_escape_on_main_prompt_if_pane_did_not_open(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("muxtower.approval.service.OPEN_WAIT_SECONDS", 0.05)
    monkeypatch.setattr("muxtower.approval.service.OPEN_POLL_SECONDS", 0.01)
    tmux = FakeTmux()
    sid, sessions, monitor, approvals, _ = _setup_codex_session(tmp_path, tmux)
    pane = sessions.record(sid).pane
    rollout = tmp_path / "rollout-deny.jsonl"
    _write_rollout(rollout, _sample_rollout_lines("call_deny", options=["A", "B"]))
    sessions.live_of(sid).transcript = str(rollout)
    tmux.pane(pane).screen = QUEUED_SCREEN
    monitor.tick()

    # S-Left does not open the pane: MUST NOT send Escape (which would interrupt Codex!).
    approvals.deny(sid)
    assert tmux.pane(pane).sent == [("key", "S-Left")]
    assert sessions.get(sid).state == AgentState.BUSY


def test_deny_sends_escape_only_after_async_question_pane_opens(tmp_path: Path, monkeypatch) -> None:
    tmux = FakeTmux()
    sid, sessions, monitor, approvals, _ = _setup_codex_session(tmp_path, tmux)
    pane = sessions.record(sid).pane
    rollout = tmp_path / "rollout-deny-open.jsonl"
    _write_rollout(rollout, _sample_rollout_lines("call_deny2", options=["A", "B"]))
    sessions.live_of(sid).transcript = str(rollout)
    tmux.pane(pane).screen = QUEUED_SCREEN
    monitor.tick()

    orig_send_key = tmux.send_key

    def on_key(ref, key: str) -> None:
        orig_send_key(ref, key)
        if key == "S-Left":
            tmux.pane(ref).screen = EXPANDED_ASYNC_SCREEN

    monkeypatch.setattr(tmux, "send_key", on_key)
    approvals.deny(sid)
    assert tmux.pane(pane).sent == [("key", "S-Left"), ("key", "Escape")]
    assert sessions.get(sid).state == AgentState.BUSY


def test_owner_composer_reply_sends_directly_and_clears_queued_question(tmp_path: Path) -> None:
    tmux = FakeTmux()
    sid, sessions, monitor, _, directory = _setup_codex_session(tmp_path, tmux)
    pane = sessions.record(sid).pane
    rollout = tmp_path / "rollout-reply.jsonl"
    _write_rollout(rollout, _sample_rollout_lines("call_reply", options=["A", "B"]))
    sessions.live_of(sid).transcript = str(rollout)
    tmux.pane(pane).screen = QUEUED_SCREEN
    tmux.pane(pane).ansi = QUEUED_SCREEN.replace("Ask Codex to do anything", "\x1b[2mAsk Codex to do anything\x1b[0m")
    monitor.tick()
    assert sessions.get(sid).state == AgentState.NEEDS_ANSWER

    held = directory.send_or_hold(sid, SendInput(text="我调的是 planner_v4.py 的 NUM_SAMPLES", enter=True))
    assert held is False
    # Never sends Escape to dismiss (composer is already focused).
    assert ("key", "Escape") not in tmux.pane(pane).sent
    assert sessions.get(sid).state == AgentState.BUSY
