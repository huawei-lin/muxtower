"""A message in a transcript is taken in: Claude Code writes it there when it starts on it, which can be a minute
before it says anything. Lines shaped as Claude Code 2.1.335 writes them for a message typed into its pane."""

import json
from pathlib import Path
from typing import Any

import pytest

from muxtower.sessions.models import ConversationItemKind as K
from muxtower.sessions.models import ItemStatus
from muxtower.sessions.transcripts import Transcripts

Line = dict[str, Any]
Prompts = list[tuple[str | None, ItemStatus | None]]
HUMAN = {"kind": "human"}


def typed(text: str, uuid: str) -> Line:
    message = {"role": "user", "content": text}
    return {"type": "user", "uuid": uuid, "origin": HUMAN, "promptSource": "typed", "message": message}


def queue(operation: str, text: str) -> Line:
    return {"type": "queue-operation", "operation": operation, "content": text}


def taken_mid_turn(text: str, uuid: str) -> Line:
    attachment = {
        "type": "queued_command", "prompt": text, "source_uuid": f"{uuid}-sent",
        "commandMode": "prompt", "origin": HUMAN,
    }  # fmt: skip
    return {"type": "attachment", "uuid": uuid, "attachment": attachment}


def ran(output: str) -> Line:
    result = {"type": "tool_result", "tool_use_id": "t1", "content": output, "is_error": False}
    return {"type": "user", "uuid": "r1", "message": {"role": "user", "content": [result]}}


def calls_a_tool() -> Line:
    call = {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "make test"}}
    return {"type": "assistant", "uuid": "a1", "message": {"role": "assistant", "content": [call]}}


def prompts(tmp_path: Path, *lines: Line) -> Prompts:
    path = tmp_path / "s.jsonl"
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return [
        (i.text, i.status)
        for i in Transcripts().conversation("s1", str(path), 0, 100, "claude-jsonl").items
        if i.kind == K.PROMPT
    ]


BUSY = [typed("Run the tests", "u1"), calls_a_tool()]


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param([typed("Plan the launch", "u1")], [("Plan the launch", None)], id="idle"),
        pytest.param(
            [*BUSY, queue("enqueue", "Check the docs"), queue("remove", "Check the docs"), ran("ok"),
             taken_mid_turn("Check the docs", "u2")],
            [("Run the tests", None), ("Check the docs", None)],
            id="busy, taken in at the next step",
        ),
        pytest.param(
            [*BUSY, queue("enqueue", "Check the docs"), queue("remove", "Check the docs"),
             ran("Command was moved to the background"), taken_mid_turn("Check the docs", "u2")],
            [("Run the tests", None), ("Check the docs", None)],
            id="busy, sent now",
        ),
        pytest.param(
            [typed("ok", "u1"), calls_a_tool(), ran("ok"), taken_mid_turn("ok", "u2")],
            [("ok", None), ("ok", None)],
            id="the same words twice are two messages",
        ),
    ],
)  # fmt: skip
def test_a_message_in_the_transcript_is_taken_in_before_any_reply(
    tmp_path: Path, lines: list[Line], expected: Prompts
) -> None:
    assert prompts(tmp_path, *lines) == expected


def test_a_message_still_queued_is_not_in_the_conversation(tmp_path: Path) -> None:
    assert prompts(tmp_path, *BUSY, queue("enqueue", "Check the docs")) == [("Run the tests", None)]
