"""When a message sent over Remote Control counts as taken in (`claude_taken_in.py`). The events are shaped as Claude
Code 2.1.335 writes them: the terminal's (its Remote Control log) names no message; the headless one (its output, seen
locally) names them on a turn's `init`, on its first assistant event and on its `result`."""

from typing import Any

from muxtower.claude_conversation import ConversationBuilder, RawEvent
from muxtower.sessions.models import ConversationItemKind as K
from muxtower.sessions.models import ItemStatus

PENDING = ItemStatus.PENDING
HEADLESS = ["interrupt_receipt_v1", "msg_lifecycle_v1"]
TERMINAL = ["agent_messages_v1"]


class Log:
    """A session's log, an event a second unless told otherwise."""

    def __init__(self) -> None:
        self.b = ConversationBuilder()
        self.seq = 0

    def add(self, source: str, kind: str, at: str | None = None, names: list[str] | None = None, **extra: Any) -> None:
        self.seq += 1
        payload: dict[str, Any] = {"type": kind, **extra}
        if names is not None:
            payload["user_message_uuids"] = names
        self.b.feed([RawEvent(self.seq, at or f"2026-01-05T10:00:{self.seq:02}Z", source, payload)])

    def sent(self, text: str, uuid: str, at: str | None = None) -> None:
        self.add("client", "user", at, uuid=uuid, message={"role": "user", "content": [{"type": "text", "text": text}]})

    def wrote(self, text: str, uuid: str, at: str | None = None, **extra: Any) -> None:
        self.add("worker", "user", at, uuid=uuid, message={"role": "user", "content": text}, **extra)

    def typed(self, text: str, uuid: str) -> None:
        self.wrote(text, uuid, origin={"kind": "human"})

    def init(self, capabilities: list[str], names: list[str] | None = None) -> None:
        self.add("worker", "system", names=names, subtype="init", capabilities=capabilities)

    def reply(self, text: str = "Yes.", names: list[str] | None = None) -> None:
        self.add("worker", "assistant", names=names, message={"content": [{"type": "text", "text": text}]})

    def ran(self) -> None:
        result = {"type": "tool_result", "tool_use_id": "t1", "content": "ok"}
        self.add("worker", "user", message={"role": "user", "content": [result]})

    def result(self, names: list[str] | None = None, subtype: str = "success") -> None:
        self.add("worker", "result", names=names, subtype=subtype)

    @property
    def prompts(self) -> list[tuple[str | None, ItemStatus | None]]:
        return [(i.text, i.status) for i in self.b.after(0, 100) if i.kind == K.PROMPT]


def headless() -> Log:
    """One message answered, in a Claude Code that names them."""
    log = Log()
    log.sent("first", "u1")
    log.init(HEADLESS, ["u1"])
    log.reply(names=["u1"])
    log.result(["u1"])
    return log


def test_interrupted_before_any_reply_it_was_taken_in() -> None:
    log = headless()
    log.sent("second", "u2")
    log.result(["u2"], "error_during_execution")
    assert log.prompts == [("first", None), ("second", None)]


def test_taken_in_mid_turn_only_the_result_names_it() -> None:
    log = headless()
    log.sent("second", "u2")
    log.init(HEADLESS, ["u2"])
    log.reply(names=["u2"])
    log.sent("third", "u3")
    log.ran()
    log.reply()
    assert log.prompts[-1] == ("third", PENDING)
    log.result(["u2", "u3"])
    assert log.prompts[-1] == ("third", None)


def test_a_message_put_back_in_the_queue_waits_until_its_later_turn() -> None:
    log = headless()
    log.sent("second", "u2")
    log.init(HEADLESS, ["u2"])
    assert log.prompts[-1] == ("second", None)
    log.result([], "error_during_execution")
    log.reply("About something else.")
    assert log.prompts[-1] == ("second", PENDING)
    log.init(HEADLESS, ["u2"])
    assert log.prompts[-1] == ("second", None)


def test_claude_code_writing_it_again_under_its_uuid_is_not_a_second_message() -> None:
    log = headless()
    log.wrote("first", "u1", isReplay=True)
    log.sent("second", "u2")
    log.wrote("second", "u2", isReplay=True)
    assert log.prompts == [("first", None), ("second", None)]


def test_held_for_hours_then_delivered_is_one_message() -> None:
    log = headless()
    log.sent("Plan the launch", "u2", "2026-01-05T11:00:00Z")
    log.wrote("Plan the launch", "u9", "2026-01-05T19:00:00Z", origin={"kind": "human"})
    log.reply(names=["u9"])
    assert log.prompts == [("first", None), ("Plan the launch", None)]


def test_denied_it_stays_pending_whatever_is_answered_after() -> None:
    log = headless()
    log.sent("denied", "u2")
    log.sent("third", "u3")
    log.init(HEADLESS, ["u3"])
    log.reply(names=["u3"])
    log.result(["u3"])
    log.init(HEADLESS)  # a turn a background task started names no message
    log.reply()
    log.result()
    assert log.prompts == [("first", None), ("denied", PENDING), ("third", None)]


def test_an_empty_list_names_nothing_and_does_not_say_that_it_names() -> None:
    log = Log()
    log.sent("first", "u1")
    log.reply(names=[])
    assert log.prompts == [("first", None)]


def test_the_session_goes_on_in_a_claude_code_that_names_none() -> None:
    log = headless()
    log.init(TERMINAL)
    log.sent("second", "u2")
    log.reply()
    assert log.prompts[-1] == ("second", None)
    older = Log()  # named some without saying it can
    older.init(["older_v1"])
    older.sent("first", "u1")
    older.reply(names=["u1"])
    older.result(["u1"])
    older.init(TERMINAL)
    older.sent("second", "u2")
    older.reply()
    assert older.prompts[-1] == ("second", None)


def test_the_reply_being_written_is_not_the_answer_to_what_was_just_sent() -> None:
    log = Log()
    log.init(TERMINAL)
    log.typed("Write a story", "t1")
    log.sent("What is 4+4?", "u1")
    log.reply("Once upon a time.")
    assert log.prompts[-1] == ("What is 4+4?", PENDING)
    log.result()
    log.reply("8")
    assert log.prompts[-1] == ("What is 4+4?", None)


def test_sent_while_a_tool_runs_it_goes_in_with_the_next_step() -> None:
    log = Log()
    log.typed("Run the tests", "t1")
    log.reply("Running them.")
    log.sent("Check the docs", "u1")
    log.ran()
    assert log.prompts[-1] == ("Check the docs", PENDING)
    log.reply("Tests pass; the docs are next.")
    assert log.prompts[-1] == ("Check the docs", None)


def test_after_an_interrupt_the_next_message_is_answered_at_once() -> None:
    log = Log()
    log.sent("Explain it all", "u1")
    log.result()
    log.wrote("[Request interrupted by user]", "x1")
    log.sent("What is 3+3?", "u2")
    log.reply("6")
    assert [status for text, status in log.prompts if text != "[Request interrupted by user]"] == [None, None]


def test_a_command_typed_there_leaves_no_turn_going() -> None:
    log = Log()
    log.typed("<command-name>/rename</command-name><command-args>docs</command-args>", "t1")
    log.sent("What is 3+3?", "u1")
    log.reply("6")
    assert log.prompts[-1] == ("What is 3+3?", None)
