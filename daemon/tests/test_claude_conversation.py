from muxtower.claude_conversation import ConversationBuilder
from muxtower.sessions.models import ConversationItemKind as K
from tests.rc_fakes import answered, assistant, permission, tool_result, user


def test_prompt_reply_and_tool_lifecycle() -> None:
    b = ConversationBuilder()
    call = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "make"}}
    b.feed([user(1, "fix the build"), assistant(2, {"type": "text", "text": "Looking."}, call)])
    changed = b.feed([tool_result(3, "t1")])
    kinds = [(i.kind, i.text, i.status) for i in b.after(0, 10)]
    assert kinds == [
        (K.PROMPT, "fix the build", None),
        (K.REPLY, "Looking.", None),
        (K.TOOL, "make", "done"),
    ]
    assert [i.kind for i in changed] == [K.TOOL]  # the finished tool is re-sent with its new status
    assert b.last_reply == "Looking."


def test_a_tool_call_keeps_its_own_description() -> None:
    b = ConversationBuilder()
    tool_input = {"command": "make check", "description": "Run checks"}
    call = {"type": "tool_use", "id": "t1", "name": "Bash", "input": tool_input}
    b.feed([assistant(1, call)])
    (item,) = b.after(0, 10)
    assert (item.text, item.description) == ("make check", "Run checks")


def test_injected_context_is_not_a_prompt_and_duplicates_are_ignored() -> None:
    b = ConversationBuilder()
    b.feed([user(1, "<system-reminder>internal</system-reminder>"), user(2, "/compact")])
    b.feed([user(2, "/compact")])
    assert [i.text for i in b.after(0, 10)] == ["/compact"]


def test_a_slash_command_shows_as_typed_and_not_what_it_expands_to() -> None:
    b = ConversationBuilder()
    typed = (
        "<command-message>loop</command-message>\n<command-name>/loop</command-name>\n"
        "<command-args>60 check mail</command-args>"
    )
    expanded = user(2, "# /loop — schedule a recurring or self-paced prompt")
    expanded.payload["isSynthetic"] = True
    b.feed([user(1, typed), expanded, user(3, "<command-name>/clear</command-name>")])
    assert [i.text for i in b.after(0, 10)] == ["/loop 60 check mail", "/clear"]


def test_permission_prompt_until_answered() -> None:
    b = ConversationBuilder()
    b.feed([permission(5, "r1", "Bash", {"command": "rm -rf build"})])
    assert b.pending and b.pending.tool_name == "Bash"
    assert b.after(0, 10)[0].status == "pending"
    changed = b.feed([answered(6, "r1", "deny")])
    assert b.pending is None and changed[0].status == "denied"


def test_question_answered() -> None:
    b = ConversationBuilder()
    questions = {"questions": [{"question": "Which DB?", "options": [{"label": "SQLite"}, {"label": "Postgres"}]}]}
    b.feed([permission(7, "q1", "AskUserQuestion", questions)])
    assert b.pending and b.pending.is_question
    assert b.after(0, 10)[0].kind == K.QUESTION
    b.feed([answered(8, "q1", answers={"Which DB?": "SQLite"})])
    assert b.after(0, 10)[0].status == "answered"


def test_the_desktop_app_s_next_step_box_offers_its_replies_until_the_owner_writes() -> None:
    b = ConversationBuilder()
    wrap_up = {"type": "tool_use", "id": "t9", "name": "mcp__ccd_turn__wrap_up", "input": {
        "recap": "Read the take-home.", "ask": "Start on it?",
        "actions": [{"label": "Start", "message": "Start on a branch."}, {"label": "Not now"}],
    }}  # fmt: skip
    b.feed([assistant(1, wrap_up), tool_result(2, "t9"), assistant(3, {"type": "text", "text": "Done reading."})])
    step, reply = b.after(0, 10)
    assert (step.kind, step.text, step.ask) == (K.NEXT_STEP, "Read the take-home.", "Start on it?")
    assert step.status == "pending"
    assert [(a.label, a.message) for a in step.actions] == [("Start", "Start on a branch."), ("Not now", "Not now")]
    assert reply.kind == K.REPLY  # no tool item for the box itself
    (answered_step, _) = b.feed([user(4, "Start on a branch.")])
    assert (answered_step.seq, answered_step.status) == (step.seq, "answered")


def test_remote_control_background_tasks_keep_session_busy_until_cleared() -> None:
    from muxtower.claude_conversation import RawEvent
    from muxtower.runtimes.models import AgentState
    from muxtower.sources.remote_control.view import RcSession, to_session

    rc = RcSession(raw={"id": "rc-1", "title": "Training", "worker_status": "idle"})
    rc.builder.feed(
        [
            RawEvent(
                seq=1,
                created_at="2026-12-15T16:00:00Z",
                source="worker",
                payload={
                    "type": "system",
                    "subtype": "background_tasks_changed",
                    "tasks": [
                        {"task_id": "t1", "description": "1 shell", "status": "running"},
                        {"task_id": "t2", "description": "1 monitor", "status": "running"},
                        {"task_id": "t3", "description": "done job", "status": "completed"},
                    ],
                },
            )
        ]
    )
    view = to_session(rc, {})
    assert view.background_tasks == ["1 shell", "1 monitor"]
    assert view.state == AgentState.BUSY

    # Individual task_started / task_updated / task_notification events update the running set too.
    rc.builder.feed(
        [
            RawEvent(
                seq=2,
                created_at="2026-12-15T16:01:00Z",
                source="worker",
                payload={"type": "system", "subtype": "task_started", "task_id": "t4", "description": "eval job"},
            ),
            RawEvent(
                seq=3,
                created_at="2026-12-15T16:02:00Z",
                source="worker",
                payload={"type": "system", "subtype": "task_notification", "task_id": "t1", "status": "completed"},
            ),
        ]
    )
    assert rc.builder.background_tasks == ["1 monitor", "eval job"]

    # When background_tasks_changed reports an empty list, RC settles back to IDLE.
    rc.builder.feed(
        [
            RawEvent(
                seq=4,
                created_at="2026-12-15T16:05:00Z",
                source="worker",
                payload={"type": "system", "subtype": "background_tasks_changed", "tasks": []},
            )
        ]
    )
    done = to_session(rc, {})
    assert done.background_tasks == []
    assert done.state == AgentState.IDLE


def test_thinking_blocks_attach_to_reply_or_tool_and_do_not_replace_last_reply() -> None:
    b = ConversationBuilder()
    call = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "pytest"}}
    b.feed(
        [
            assistant(1, {"type": "thinking", "thinking": "Run tests first."}, call),
            assistant(2, {"type": "thinking", "thinking": "Check the equation first."}),
            assistant(3, {"type": "text", "text": "The answer is 42."}),
        ]
    )
    assert [(i.kind, i.text, i.thinking) for i in b.after(0, 10)] == [
        (K.TOOL, "pytest", "Run tests first."),
        (K.REPLY, "The answer is 42.", "Check the equation first."),
    ]
    assert b.last_reply == "The answer is 42."
