"""Synthetic Antigravity CLI captures. A dialog is active only at the bottom, outside the composer."""

from datetime import datetime
from zoneinfo import ZoneInfo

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
    ("prefix", "capture", "state", "detail"),
    [
        ("> Review this\n\n", screens.AGY_EDIT, AgentState.NEEDS_PERMISSION, "Accept this file edit?"),
        ("> 1. Run tests\n> Quoted context\n\n", screens.AGY_COMMAND, AgentState.NEEDS_PERMISSION, "Run this command?"),
        (
            "Summary\n" + screens.RULE + "\n> run pytest\n\n",
            screens.AGY_COMMAND,
            AgentState.NEEDS_PERMISSION,
            "Run this command?",
        ),
        ("> Inspect MCP tool\n\n", screens.AGY_TOOL, AgentState.NEEDS_PERMISSION, "Allow calling this tool?"),
        ("> Build it\n\n", screens.AGY_QUESTION, AgentState.NEEDS_ANSWER, "Pick a build"),
    ],
)
def test_user_prompts_and_quotes_above_dialog_still_detect_approval(
    runtime: Runtime, prefix: str, capture: str, state: AgentState, detail: str
) -> None:
    found = runtime.classify(prefix + capture + "\n")
    assert (found.state, found.detail) == (state, detail)
    assert found.menu is not None and len(found.options) >= 2


@pytest.mark.parametrize(
    ("heading", "choices", "expected_detail", "expected_labels"),
    [
        (
            "🔓 Allow sandbox bypass for command execution?",
            [
                "> 1. Yes, run command",
                "  2. Yes, and always allow in this conversation for commands that start with",
                "     'git fetch'",
                "  3. No, cancel",
                "  4. No, and always deny for commands that start with 'git fetch' in this",
                "     conversation",
            ],
            "Allow sandbox bypass for command execution?",
            [
                "Yes, run command",
                "Yes, and always allow in this conversation for commands that start with 'git fetch'",
                "No, cancel",
                "No, and always deny for commands that start with 'git fetch' in this conversation",
            ],
        ),
        (
            "Allow access to this file?",
            [
                "> 1. Yes, allow access",
                "  2. Yes, and always allow access to '/tmp/outside.txt' in this conversation",
                "  3. No, deny access",
            ],
            "Allow access to this file?",
            [
                "Yes, allow access",
                "Yes, and always allow access to '/tmp/outside.txt' in this conversation",
                "No, deny access",
            ],
        ),
        (
            "Allow access to this URL?",
            ["> 1. Yes, allow access", "  2. No, deny access"],
            "Allow access to this URL?",
            ["Yes, allow access", "No, deny access"],
        ),
        (
            "Allow creation of this file?",
            ["> 1. Yes, allow creation", "  2. No, deny creation"],
            "Allow creation of this file?",
            ["Yes, allow creation", "No, deny creation"],
        ),
        (
            "Allow administrator elevation?",
            ["> 1. Yes, elevate", "  2. No, deny permission"],
            "Allow administrator elevation?",
            ["Yes, elevate", "No, deny permission"],
        ),
        (
            "Grant requested permission?",
            ["> 1. Yes, grant permission", "  2. No, deny permission"],
            "Grant requested permission?",
            ["Yes, grant permission", "No, deny permission"],
        ),
        (
            "Do you want to proceed?",
            ["> 1. Yes, proceed", "  2. No, decline"],
            "Do you want to proceed?",
            ["Yes, proceed", "No, decline"],
        ),
    ],
)
def test_antigravity_1_6_permission_dialogs_and_wrapped_choices(
    runtime: Runtime, heading: str, choices: list[str], expected_detail: str, expected_labels: list[str]
) -> None:
    screen = (
        "> 请帮我执行这个操作\n\n"
        + f"Requesting permission for:\n   example\n\n{heading}\n"
        + "\n".join(choices)
        + "\n\n  ↑/↓ Navigate · tab Amend\n"
        + "esc to cancel                                              Gemini · high\n"
    )
    found = runtime.classify(screen)
    assert (found.state, found.detail) == (AgentState.NEEDS_PERMISSION, expected_detail)
    assert found.menu is not None and found.menu.cursor == 0
    assert [o.label for o in found.options] == expected_labels


def test_command_with_always_deny_and_wrapped_options(runtime: Runtime) -> None:
    screen = (
        "> run git push\n\n"
        f"Command\n{screens.RULE}\n\n"
        "Requesting permission for:\n   git push fork fix/test\n\n"
        "Run this command?\n"
        "> 1. Yes, run command\n"
        "  2. Yes, and always allow in this conversation for commands that start with\n"
        "     'git push'\n"
        "  3. No, cancel\n"
        "  4. No, and always deny for commands that start with 'git push' (Persist to\n"
        "     settings.json)\n\n"
        "  ↑/↓ Navigate · tab Amend · ctrl+g edit/expand command\n"
        "esc to cancel                                              Gemini · high\n"
    )
    found = runtime.classify(screen)
    assert (found.state, found.rule, found.detail) == (AgentState.NEEDS_PERMISSION, "command", "Run this command?")
    assert [o.key for o in found.options] == ["1", "2", "3", "4"]
    assert found.menu is not None
    assert [s.key for s in runtime.select_steps(found.menu, "3")] == ["Down", "Down", "Enter"]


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


# --- the quota limit: a dialog under the box, the banner on its own (made-up plan and ids) ----------------

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=ZoneInfo("America/Los_Angeles"))
RESETS = datetime(2026, 12, 21, 22, 11, tzinfo=ZoneInfo("America/Los_Angeles"))
QUOTA_CHOICES = [
    "Upgrade your plan · Higher rate limits and faster quota refreshes",
    "Switch model · Continue with another available model (/model)",
    "Not now · Wait until quota resets Dec 21 at 10:11 PM",
]


def test_quota_dialog_is_a_question_with_three_choices_and_a_reset(runtime: Runtime) -> None:
    found = runtime.classify(screens.AGY_QUOTA_DIALOG, NOW)
    assert (found.state, found.rule, found.kind) == (AgentState.NEEDS_ANSWER, "quota-limit", "dialog")
    assert found.detail == "Quota limit reached  (Example Starter Quota)"
    assert [(o.key, o.label) for o in found.options] == [(str(i), c) for i, c in enumerate(QUOTA_CHOICES, 1)]
    assert found.menu is not None and found.menu.cursor == 0
    assert found.resets_at == RESETS
    # Never answered for the owner: nothing recommended, nothing auto-approved.
    assert runtime.choose_option(found.state, found.options) is None
    assert not runtime.config.auto_approve_states
    # Each choice is reached by arrows over the labels alone (the descriptions take no step).
    assert [s.key for s in runtime.select_steps(found.menu, "1")] == ["Enter"]
    assert [s.key for s in runtime.select_steps(found.menu, "2")] == ["Down", "Enter"]
    assert [s.key for s in runtime.select_steps(found.menu, "3")] == ["Down", "Down", "Enter"]


def test_quota_dialog_with_the_cursor_further_down(runtime: Runtime) -> None:
    text = screens.AGY_QUOTA_DIALOG.replace("> Upgrade", "  Upgrade").replace("  Not now", "> Not now")
    found = runtime.classify(text, NOW)
    assert found.state == AgentState.NEEDS_ANSWER and found.menu is not None and found.menu.cursor == 2
    assert [s.key for s in runtime.select_steps(found.menu, "1")] == ["Up", "Up", "Enter"]


@pytest.mark.parametrize(
    "text",
    [
        screens.AGY_QUOTA_DIALOG.replace("> Upgrade", "  Upgrade"),  # no cursor
        screens.AGY_QUOTA_DIALOG.replace("  Higher rate", "> Higher rate").replace("> Upgrade", "  Upgrade"),
        screens.AGY_QUOTA_DIALOG.replace("  Continue with another available model (/model)\n", ""),  # half a choice
        screens.AGY_QUOTA_DIALOG.rsplit("\n", 2)[0],  # no footer yet
        screens.AGY_QUOTA_DIALOG + "\nmore output",
        # Quoted in the conversation above the box, it is no dialog.
        screens.AGY_QUOTA_DIALOG.split(screens.RULE + "\n>\n")[1] + "\n" + screens.AGY_READY,
    ],
)
def test_no_quota_choices_from_a_partial_or_quoted_dialog(runtime: Runtime, text: str) -> None:
    found = runtime.classify(text, NOW)
    assert found.state not in APPROVABLE_STATES and not found.options


def test_quota_banner_alone_is_an_error_with_its_reset(runtime: Runtime) -> None:
    found = runtime.classify(screens.AGY_QUOTA_CLOSED, NOW)
    assert (found.state, found.rule) == (AgentState.ERROR, "quota-banner")
    assert found.detail == "You've reached your Example Starter Quota quota limit. Resets Dec 21 at 10:11 PM."
    assert found.resets_at == RESETS and not found.options


def test_quota_banner_without_a_reset_says_none(runtime: Runtime) -> None:
    text = screens.AGY_QUOTA_CLOSED.replace(" Resets Dec 21 at 10:11 PM.", "")
    found = runtime.classify(text, NOW)
    assert found.state == AgentState.ERROR and found.resets_at is None


@pytest.mark.parametrize(
    ("text", "state"),
    [
        # A new turn after the banner: it no longer counts.
        (screens.AGY_QUOTA_CLOSED.replace(screens.RULE + "\n>", "> try again\n\n" + screens.RULE + "\n>", 1), None),
        (screens.AGY_QUOTA_BANNER + "> try again\n" + screens.AGY_BUSY, AgentState.BUSY),
        (screens.AGY_READY, AgentState.IDLE),
        (screens.AGY_BUSY, AgentState.BUSY),
    ],
)
def test_ordinary_screens_are_unaffected(runtime: Runtime, text: str, state: AgentState | None) -> None:
    found = runtime.classify(text, NOW)
    assert found.rule not in ("quota-limit", "quota-banner") and found.resets_at is None
    if state is not None:
        assert found.state == state


@pytest.mark.parametrize("indent", ["", " "])
def test_current_sign_in_stays_manual(runtime: Runtime, indent: str) -> None:
    rows = [
        "Select login method:",
        "> 1. Continue with Google",
        "  2. Use enterprise SSO",
        "",
        "  ↑/↓ Navigate · enter Select",
    ]
    screen = "\n".join(indent + row if row else "" for row in rows)
    found = runtime.classify(screen)
    assert found.state == AgentState.NEEDS_ANSWER
    assert found.login and not found.options
    assert runtime.classify(screen + "\n> /model").rule != "sign-in"
