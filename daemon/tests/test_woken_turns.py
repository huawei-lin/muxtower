"""A turn no prompt started (a monitor's notice, a schedule, a goal going on) opens with a `woken` item, so the app
never takes it for the turn of whoever wrote last."""

import json
from typing import Any

import pytest

from muxtower.agents.agy import AgyTranscript
from muxtower.agents.codex.rollout import RolloutBuilder
from muxtower.claude_conversation import ConversationBuilder, RawEvent
from muxtower.sessions.models import ConversationItem
from muxtower.sessions.transcripts import ClaudeTranscript
from muxtower.sources.codex.items import ThreadItems

TASK = "[muxtower task from docs (no role) · agent-vm~0dc3d02e1c61] Review “the draft”…"
NOTICE = '<task-notification>\n<task-id>b1</task-id>\n<summary>Monitor event: "jobs"</summary>\n</task-notification>'


def said(items: list[ConversationItem]) -> list[tuple[str, bool]]:
    return [(i.text or i.tool_name or i.kind.value, bool(i.woken)) for i in items]


def lines(*rows: dict[str, Any]) -> list[bytes]:
    return [json.dumps(r, ensure_ascii=False).encode() for r in rows]


def user(text: str, **more: Any) -> dict[str, Any]:
    return {"type": "user", "message": {"role": "user", "content": text}, **more}


def agent(*blocks: dict[str, Any]) -> dict[str, Any]:
    return {"type": "assistant", "message": {"role": "assistant", "content": list(blocks)}}


def text(words: str) -> dict[str, Any]:
    return {"type": "text", "text": words}


BASH = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}


@pytest.mark.parametrize(
    "wake",
    [
        user(NOTICE, origin={"kind": "task-notification", "producer": "session-task"}, turnOrigin="task_notification"),
        user(NOTICE),  # an older line, which says no origin
        user("Check the download, then go on", isMeta=True, turnOrigin="scheduled"),
    ],
)
def test_claude_marks_the_first_item_of_a_turn_it_was_woken_for(wake: dict[str, Any]) -> None:
    items = ClaudeTranscript().feed_lines(
        lines(
            user(TASK, origin={"kind": "human"}),
            agent(text("Reviewed.")),
            wake,
            agent({"type": "thinking", "thinking": "hm"}),
            agent(text("Looking."), BASH),
            agent(text("训练完成。")),
            user("Thanks", origin={"kind": "human"}),
            agent(text("Sure.")),
        )
    )
    assert said(items) == [
        (TASK, False), ("Reviewed.", False),
        ("Looking.", True), ("ls", False), ("训练完成。", False),
        ("Thanks", False), ("Sure.", False),
    ]  # fmt: skip


def test_a_tool_call_keeps_the_mark_when_its_result_comes() -> None:
    builder = ClaudeTranscript()
    result = {"type": "tool_result", "tool_use_id": "t1", "content": "ok"}
    builder.feed_lines(lines(user(TASK), agent(text("ok")), user(NOTICE), agent(BASH)))
    done = builder.feed_lines(lines({"type": "user", "message": {"role": "user", "content": [result]}}))
    assert [(i.status, i.woken) for i in done] == [("done", True)]


def test_a_notice_taken_in_mid_turn_starts_no_turn() -> None:
    queued = {"type": "queued_command", "commandMode": "task-notification", "prompt": NOTICE}
    items = ClaudeTranscript().feed_lines(
        lines(user(TASK), agent(BASH), {"type": "attachment", "attachment": queued}, agent(text("Reviewed.")))
    )
    assert not any(i.woken for i in items)


def test_a_prompt_after_a_notice_is_answered_as_that_prompt() -> None:
    items = ClaudeTranscript().feed_lines(lines(user(NOTICE), user(TASK), agent(text("Reviewed."))))
    assert said(items) == [(TASK, False), ("Reviewed.", False)]


def test_other_meta_lines_stay_out() -> None:
    items = ClaudeTranscript().feed_lines(
        lines(user(TASK), user("[Image: original 10x10]", isMeta=True), agent(text("Reviewed.")))
    )
    assert said(items) == [(TASK, False), ("Reviewed.", False)]


def test_words_that_only_quote_a_notice_are_a_prompt() -> None:
    items = ClaudeTranscript().feed_lines(lines(user(f"What is {NOTICE}?"), agent(text("A notice."))))
    assert [i.kind.value for i in items] == ["prompt", "reply"] and not items[1].woken


def test_remote_controls_log_is_read_the_same() -> None:
    events = [user(TASK), agent(text("Reviewed.")), {"type": "result", "subtype": "success"}, user(NOTICE), agent(BASH)]
    items = ConversationBuilder().feed([RawEvent(i, None, "worker", e) for i, e in enumerate(events, 1)])
    assert [(i.kind.value, bool(i.woken)) for i in items] == [
        ("prompt", False), ("reply", False), ("result", False), ("tool", True),
    ]  # fmt: skip


def event(kind: str, **more: Any) -> dict[str, Any]:
    return {"type": "event_msg", "payload": {"type": kind, **more}}


def test_codex_going_on_with_its_goal_is_woken() -> None:
    goal = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "<codex_internal_context>"}]}
    call = {"type": "function_call", "name": "exec_command", "call_id": "c1", "arguments": '{"cmd": "ls"}'}
    prompted = {"type": "UserMessage", "content": [{"type": "text", "text": "Thanks"}]}
    items = RolloutBuilder().feed_lines(
        lines(
            event("task_started"), event("user_message", message=TASK), event("agent_message", message="Reviewed."),
            event("task_complete"),
            event("task_started"), {"type": "response_item", "payload": goal},
            {"type": "response_item", "payload": call},
            event("agent_message", message="Trained."), event("task_complete"),
            event("task_started"), event("item_completed", item=prompted),
            event("agent_message", message="Sure."),
        )
    )  # fmt: skip
    assert [(i.kind.value, bool(i.woken)) for i in items if i.kind != "result"] == [
        ("prompt", False), ("reply", False), ("tool", True), ("reply", False), ("prompt", False), ("reply", False),
    ]  # fmt: skip


def test_a_live_codex_thread_keeps_the_mark_as_an_item_completes() -> None:
    thread = ThreadItems()
    thread.turn_started()
    thread.item({"type": "userMessage", "id": "u1", "content": [{"type": "text", "text": TASK}]}, completed=True)
    reply = thread.item({"type": "agentMessage", "id": "a1", "text": "Reviewed."}, completed=True)
    assert reply is not None and not reply.woken
    thread.turn_started()
    run = {"type": "commandExecution", "id": "c1", "command": "ls", "status": "inProgress"}
    started = thread.item(run, completed=False)
    ended = thread.item({**run, "status": "completed"}, completed=True)
    after = thread.item({"type": "agentMessage", "id": "a2", "text": "Trained."}, completed=True)
    assert started and ended and after
    assert (started.woken, ended.woken, after.woken) == (True, True, False)


def test_a_live_codex_tool_ending_late_leaves_the_next_turns_mark() -> None:
    thread = ThreadItems()
    run = {"type": "commandExecution", "id": "c1", "command": "ls", "status": "inProgress"}
    thread.item(run, completed=False)
    thread.turn_started()
    late = thread.item({**run, "status": "completed"}, completed=True)
    reply = thread.item({"type": "agentMessage", "id": "a1", "text": "Trained."}, completed=True)
    assert late and reply and (bool(late.woken), reply.woken) == (False, True)


def test_antigravity_is_woken_only_after_its_last_word() -> None:
    call = {"name": "run_command", "args": {"CommandLine": '"ls"'}}
    finished = {"type": "SYSTEM_MESSAGE", "source": "SYSTEM", "content": "<SYSTEM_MESSAGE> Task finished"}

    def planner(content: str = "", *calls: dict[str, Any]) -> dict[str, Any]:
        return {"type": "PLANNER_RESPONSE", "source": "MODEL", "content": content, "tool_calls": list(calls)}

    def prompt(words: str) -> dict[str, Any]:
        return {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": f"<USER_REQUEST>{words}</USER_REQUEST>"}

    items = AgyTranscript().feed_lines(
        lines(
            prompt(TASK), planner("", call), finished, planner("Reviewed."),  # mid-turn: its answer
            finished, finished, planner("", call), planner("Trained."),
            finished, prompt("Thanks"), planner("Sure."),
        )
    )  # fmt: skip
    assert [(i.kind.value, bool(i.woken)) for i in items] == [
        ("prompt", False), ("tool", False), ("reply", False),
        ("tool", True), ("reply", False),
        ("prompt", False), ("reply", False),
    ]  # fmt: skip
