"""Synthetic Antigravity CLI captures. A dialog is active only at the bottom, outside the composer."""

import pytest

from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.runtimes.spec import Runtime, load_runtimes
from tests import screens


@pytest.fixture(scope="module")
def runtime() -> Runtime:
    return load_runtimes(None)["antigravity"]


@pytest.mark.parametrize(
    ("capture", "state", "detail", "labels", "cursor"),
    [
        (
            screens.AGY_EDIT,
            AgentState.NEEDS_PERMISSION,
            "Accept this file edit?",
            ["Yes, accept this change", "No, reject this change"],
            0,
        ),
        (
            screens.AGY_TOOL,
            AgentState.NEEDS_PERMISSION,
            "Allow calling this tool?",
            [
                "Yes, allow tool call",
                "Yes, and always allow tool 'example/inspect' in this conversation",
                "No, deny tool call",
            ],
            0,
        ),
        (
            screens.AGY_COMMAND,
            AgentState.NEEDS_PERMISSION,
            "Run this command?",
            [
                "Yes, run command",
                "Yes, and always allow in this conversation for commands that start with 'pytest'",
                "Yes, and always allow for commands that start with 'pytest' (Persist to settings.json)",
                "No, cancel",
            ],
            3,
        ),
        (screens.AGY_QUESTION, AgentState.NEEDS_ANSWER, "Pick a build", ["Debug", "Release"], 0),
    ],
)
def test_current_dialog(
    runtime: Runtime, capture: str, state: AgentState, detail: str, labels: list[str], cursor: int
) -> None:
    found = runtime.classify("Previous reply\n" + capture + "\n")
    assert (found.state, found.detail) == (state, detail)
    assert found.menu and found.menu.cursor == cursor
    assert [(o.key, o.label) for o in found.options] == [(str(i), label) for i, label in enumerate(labels, 1)]
    assert runtime.choose_option(state, found.options) is None
    assert not runtime.config.auto_approve_states
    assert runtime.parse_menu(capture) is None


@pytest.mark.parametrize(
    "text",
    [
        screens.AGY_EDIT + "\nmore output",
        screens.AGY_TOOL + "\n" + screens.AGY_READY,
        screens.AGY_COMMAND + "\n" + screens.AGY_BUSY,
        screens.AGY_EDIT[screens.AGY_EDIT.index(">") :],
        screens.AGY_TOOL.replace("  3.", "  4."),
        screens.AGY_EDIT.replace("> 1.", "  1."),
        screens.AGY_EDIT.replace("  2.", "> 2."),
        screens.AGY_QUESTION.replace("  2.", "  3."),
        screens.AGY_QUESTION.replace("Debug", "[ ] Debug"),
        screens.AGY_QUESTION.replace("enter Submit", "space Toggle · enter Submit"),
        screens.AGY_QUESTION.replace("1/1", "1/2"),
        screens.AGY_COMMAND.replace("  3.", "  2."),
        screens.AGY_EDIT.rsplit("\n", 1)[0],
        screens.AGY_TOOL + "\n" + screens.AGY_EDIT.rsplit("\n", 1)[0],
        "> Review this\n" + screens.AGY_EDIT,
        "> 1. Review this\n" + screens.AGY_EDIT,
        screens.AGY_EDIT + "\n" + screens.AGY_TOOL,
        screens.AGY_QUESTION + "\n" + screens.AGY_QUESTION,
        screens.RULE + "\n> Review this\n" + "continued\n" * 80 + screens.AGY_EDIT,
        screens.RULE + "\n> Review this\n" + screens.AGY_QUESTION + "\n" + screens.RULE,
        "Allow calling this tool?\n> 1. Yes, allow tool call\n  2. No, deny tool call",
        '  asks (data from the session): "Allow calling this tool?"\n  options: 1="Yes, allow tool call"',
    ],
)
def test_no_keys_from_history_drafts_or_partial_menus(runtime: Runtime, text: str) -> None:
    assert runtime.classify(text).state not in APPROVABLE_STATES
    assert runtime.parse_menu(text) is None


@pytest.mark.parametrize(
    ("text", "state"),
    [
        (screens.AGY_COMPLETIONS, AgentState.IDLE),
        (screens.AGY_COMPLETIONS.replace("/br\n", "@src\n"), AgentState.IDLE),
        (screens.AGY_COMPLETIONS.replace("/br\n", "line\n" * 45), AgentState.IDLE),
        ("⣯  Generating...\n" + screens.AGY_COMPLETIONS, AgentState.BUSY),
        ("⣯  Generating...\n" + screens.AGY_TASK, AgentState.IDLE),
        (screens.AGY_TASK.replace("? for shortcuts", "esc to cancel"), AgentState.BUSY),
        (screens.AGY_QUEUED, AgentState.BUSY),
        (screens.AGY_READY.replace(">", "> esc to cancel"), AgentState.IDLE),
    ],
)
def test_composer(runtime: Runtime, text: str, state: AgentState) -> None:
    found = runtime.classify(text)
    assert found.state == state and not found.box_missing
    assert runtime.parse_menu(text) is None


def test_side_question(runtime: Runtime) -> None:
    assert runtime.classify("Thinking... (Enter/Esc to cancel)").state == AgentState.BUSY


def test_only_current_question_supplies_detail(runtime: Runtime) -> None:
    text = "Question 1/1: Old question\n  1. Old choice\n" + screens.AGY_QUESTION
    assert runtime.classify(text).detail == "Pick a build"
