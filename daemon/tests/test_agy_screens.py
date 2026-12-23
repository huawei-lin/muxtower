"""Synthetic Antigravity CLI captures. A dialog is active only at the bottom, outside the composer."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from muxtower.runtimes.models import APPROVABLE_STATES, AgentState, Option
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
    # A permission is recommended and auto-approved for this once only; a question is never picked.
    assert runtime.choose_option(state, found.options) == ("1" if state == AgentState.NEEDS_PERMISSION else None)
    assert runtime.config.auto_approve_states == [AgentState.NEEDS_PERMISSION]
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


@pytest.mark.parametrize(
    "labels",
    [
        ["Yes, and always allow in this conversation for commands that start with 'rm'", "No, cancel"],
        ["Yes, and always allow for commands that start with 'rm' (Persist to settings.json)", "No, cancel"],
        ["Yes, allow and save to settings.json", "No, cancel"],
    ],
)
def test_a_lasting_rule_is_never_picked(runtime: Runtime, labels: list[str]) -> None:
    options = [Option(key=str(i), label=label) for i, label in enumerate(labels, 1)]
    assert runtime.choose_option(AgentState.NEEDS_PERMISSION, options) is None


DIALOGS = {
    "edit": screens.AGY_EDIT,
    "tool": screens.AGY_TOOL,
    "command": screens.AGY_COMMAND,
    "question": screens.AGY_QUESTION,
    "multiselect": "Question 1/2: Select targets\n\n> 1. [ ] Linux node\n  2. [x] macOS node\n\nesc to cancel",
    "quota": screens.AGY_QUOTA_DIALOG,
    "trust": screens.AGY_TRUST,
    "unknown heading": "Something new?\n> 1. Yes\n  2. No\n\n  ↑/↓ Navigate · enter Confirm",
}


@pytest.mark.parametrize("dialog", DIALOGS.values(), ids=DIALOGS)
def test_no_input_box_while_a_dialog_shows_under_it(runtime: Runtime, dialog: str) -> None:
    """An Enter pressed again for a message still in a retained composer would answer the dialog under it."""
    box = f"{screens.RULE}\n> run the tests\n{screens.RULE}\n"
    assert runtime.typed_in(box + "? for shortcuts") == "run the tests"
    assert runtime.typed_in(box + " Press up to edit queued messages\n" + dialog) is None
    assert runtime.typed_in(box + dialog) is None


def test_the_input_box_still_shows_over_the_completions_menu(runtime: Runtime) -> None:
    menu = "> /model   Set a model\n\n  ↑/↓ Navigate · enter Select · tab Complete\nesc to cancel"
    assert runtime.typed_in(f"{screens.RULE}\n> /mod\n{screens.RULE}\n{menu}") == "/mod"


def test_side_question(runtime: Runtime) -> None:
    assert runtime.classify("Thinking... (Enter/Esc to cancel)").state == AgentState.BUSY


def test_only_current_question_supplies_detail(runtime: Runtime) -> None:
    text = "Question 1/1: Old question\n  1. Old choice\n" + screens.AGY_QUESTION
    assert runtime.classify(text).detail == "Pick a build"


def test_multi_question_blank_line_wrapped_cjk_and_multiselect_dialogs(runtime: Runtime) -> None:
    """Real Antigravity 1.6 multi-question dialogs (blank line after heading, column-0 wrapped CJK options,
    → Next / ← Prev / ctrl+r Review footers) and multi-select checkbox dialogs must classify as needs_answer
    instead of falling through to `working` (esc to cancel)."""
    q1 = (
        "Question 1/2: 这个中途修改 permission 的按钮希望放在界面哪里？\n\n"
        "> 1. (Recommended) Session 顶部 Header 独立按钮（显示盾牌/当前权限模式，点击直接下拉选择）\n"
        "  2. Session 右上角「…」更多菜单中新增子项（与 Auto-approve prompts 相邻）\n"
        "  3. 底部输入框 Composer 工具栏内按钮\n"
        "  4. Write-in...\n\n"
        "  ↑/↓ Navigate · → Next · enter Select · esc Skip · ctrl+r Review\n"
        "esc to cancel\n"
    )
    found = runtime.classify(q1)
    assert found.state == AgentState.NEEDS_ANSWER and found.rule == "question"
    assert found.detail == "Question 1/2: 这个中途修改 permission 的按钮希望放在界面哪里？"
    assert found.menu is not None and found.menu.cursor == 0
    assert [o.key for o in found.options] == ["1", "2", "3", "4"]
    assert found.options[3].label == "Write-in..."

    # Column-0 wrapped CJK prose + Q2/2 footer with ← Prev and enter Submit All.
    q2 = (
        "Question 2/2: 切换 permission 模式的底层方式更倾向哪一种？\n\n"
        "  1. (Recommended) 混合模式：TUI 原生支持秒切的模式直接无重启切换（Claude/Antigravity\n"
        "用 Shift+Tab、Codex 用 /permissions）\n"
        "> 2. 统一用 resume 原地重启切换\n"
        "  3. Write-in...\n\n"
        "  ↑/↓ Navigate · ← Prev · enter Submit All · esc Skip · ctrl+r Review\n"
        "esc to cancel\n"
    )
    found2 = runtime.classify(q2)
    assert found2.state == AgentState.NEEDS_ANSWER and found2.rule == "question"
    assert found2.detail == "Question 2/2: 切换 permission 模式的底层方式更倾向哪一种？"
    assert found2.menu is not None and found2.menu.cursor == 1
    assert "Shift+Tab" in found2.options[0].label

    # Multi-select question alerts as needs_answer (dialog, no auto-generated Enter buttons on checkboxes).
    multi = (
        "Question 1/2: Select targets\n\n"
        "> 1. [ ] Linux node\n"
        "  2. [x] macOS node\n"
        "  3. Write-in...\n\n"
        "  ↑/↓ Navigate · → Next · space Toggle · enter Select · esc Skip · ctrl+r Review\n"
        "esc to cancel\n"
    )
    found_multi = runtime.classify(multi)
    assert found_multi.state == AgentState.NEEDS_ANSWER and found_multi.rule == "question-multiselect"
    assert found_multi.kind == "dialog" and not found_multi.options
    assert found_multi.detail == "Question 1/2: Select targets"

    # Ready rule stays idle even with Goal + multiple background tasks or Agent(...) subagents in the tray.
    tray_ready = (
        f"{screens.RULE}\n>\n{screens.RULE}\n"
        "  ● Goal: Verify PR #69\n"
        "  ● [11:57:36] claude -p review ... running\n"
        "  ● Agent(self: Reviewer) · Gemini Neon  Generating · 1m10s\n"
        f"{screens.RULE}\n"
        "? for shortcuts   auto · 2 task(s) · 1 subagent(s)\n"
    )
    ready_cls = runtime.classify(tray_ready)
    assert ready_cls.state == AgentState.IDLE and ready_cls.rule == "ready"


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
    assert runtime.config.auto_approve_states == [AgentState.NEEDS_PERMISSION]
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


def test_prompt_ready_and_quota_1_6_screens_with_earlier_scrollback(runtime: Runtime) -> None:
    earlier = f"{screens.RULE}\n> earlier user message\n\n○ Thought for 4.2s\n  reply without a full-width rule\n\n"
    # 1. `prompt` must anchor to the real bottom box (not the earlier scrollback prompt).
    tab_ready = f"{earlier}{screens.RULE}\n>\n{screens.RULE}\n? for shortcuts\t\t\t auto · Gemini Neon · high\n"
    lines = tab_ready.rstrip().splitlines()
    assert runtime.box_at(lines) == len(lines) - 4
    cls_tab = runtime.classify(tab_ready)
    assert (cls_tab.state, cls_tab.rule) == (AgentState.IDLE, "ready")

    # 2. `ready` allows the transient `press esc again to rewind` line above `? for shortcuts`.
    rewind_ready = (
        f"{earlier}{screens.RULE}\n>\n{screens.RULE}\n"
        "  press esc again to rewind\n"
        "? for shortcuts   accept-edits · Gemini Neon · high\n"
    )
    cls_rewind = runtime.classify(rewind_ready)
    assert (cls_rewind.state, cls_rewind.rule) == (AgentState.IDLE, "ready")

    # 3. Antigravity 1.6+ quota dialog with 4th single-line `Not now`, blank line before status, and earlier prompt.
    quota_1_6 = (
        f"{earlier}"
        "⚠ You've reached your Google AI Ultra quota limit. Resets 9:05 PM.\n"
        "Upgrade your plan:\n"
        "https://antigravity.google/g1-upgrade?utm_campaign=argon_cli_limit\n"
        "Error ID: eb031aa4-3c29-4b0b-9df0-8f05b8316ebe-634\n\n"
        f"{screens.RULE}\n>\n{screens.RULE}\n"
        "Antigravity CLI  quota limit reached\n"
        "Quota limit reached  (Google AI Ultra)\n\n"
        "> Upgrade your plan\n"
        "  Higher rate limits and faster quota refreshes\n"
        "  Add AI credits\n"
        "  Purchase top-up credits in your browser\n"
        "  Switch model\n"
        "  Continue with another available model (/model)\n"
        "  Not now\n\n"
        "Keyboard: ↑/↓ Navigate  enter Select  esc Close\n\n"
        "                                         auto · Claude Opus 5.5 · medium\n"
    )
    cls_quota = runtime.classify(quota_1_6, NOW)
    assert (cls_quota.state, cls_quota.rule, cls_quota.kind) == (AgentState.NEEDS_ANSWER, "quota-limit", "dialog")
    assert cls_quota.detail == "Quota limit reached  (Google AI Ultra)"
    assert [(o.key, o.label) for o in cls_quota.options] == [
        ("1", "Upgrade your plan · Higher rate limits and faster quota refreshes"),
        ("2", "Add AI credits · Purchase top-up credits in your browser"),
        ("3", "Switch model · Continue with another available model (/model)"),
        ("4", "Not now"),
    ]
    assert cls_quota.menu is not None and cls_quota.menu.cursor == 0
    # Cursor on the single-line 4th option `> Not now` is also recognized.
    cls_not_now = runtime.classify(quota_1_6.replace("> Upgrade", "  Upgrade").replace("  Not now", "> Not now"), NOW)
    assert cls_not_now.menu is not None and cls_not_now.menu.cursor == 3

    # 4. Warning-sign (`⚠`) quota banner alone above the box classifies as `error` with reset time.
    banner_only = (
        f"{earlier}"
        "⚠ You've reached your Google AI Ultra quota limit. Resets 9:05 PM.\n"
        "Upgrade your plan:\n"
        "https://antigravity.google/g1-upgrade\n\n"
        f"{screens.RULE}\n>\n{screens.RULE}\n"
        "? for shortcuts   auto · Claude Opus 5.5 · medium\n"
    )
    cls_banner = runtime.classify(banner_only, NOW)
    assert (cls_banner.state, cls_banner.rule) == (AgentState.ERROR, "quota-banner")
    assert cls_banner.detail == "You've reached your Google AI Ultra quota limit. Resets 9:05 PM."
    assert cls_banner.resets_at is not None and cls_banner.resets_at.hour == 21 and cls_banner.resets_at.minute == 5


# --- a turn stopped with Escape: Antigravity sends no hook, so the screen alone says it ended ---------


@pytest.mark.parametrize(
    "text",
    [
        screens.AGY_INTERRUPTED,
        screens.AGY_INTERRUPTED_DRAFT,
        screens.AGY_INTERRUPTED_DRAFT.replace("> a draft", "> a draft\nof two lines"),
        screens.AGY_INTERRUPTED_DRAFT.replace("Antigravity CLI do", "Antigravity\n     CLI do"),
        screens.AGY_INTERRUPTED_DRAFT.replace("do instead?", "do inste"),  # a narrow pane cuts it short
    ],
)
def test_an_interrupted_turn_is_idle_with_anything_in_the_box(runtime: Runtime, text: str) -> None:
    assert runtime.classify(text).state == AgentState.IDLE


@pytest.mark.parametrize(
    "text",
    [
        # A new turn under the stopped one.
        screens.AGY_INTERRUPTED_DRAFT.replace(
            "do instead?", f"do instead?\n{screens.RULE}\n> go on\n⣯  Generating..."
        ).replace(screens.AGY_STATUS, "esc to cancel" + screens.AGY_STATUS),
        # Still working, with a draft typed over it: the hint under the box wins.
        screens.AGY_INTERRUPTED_DRAFT.replace(screens.AGY_STATUS, "esc to cancel" + screens.AGY_STATUS),
    ],
)
def test_an_earlier_interrupted_turn_does_not_hide_work(runtime: Runtime, text: str) -> None:
    assert runtime.classify(text).state == AgentState.BUSY


def test_quoted_interrupted_words_are_not_a_stopped_turn(runtime: Runtime) -> None:
    text = screens.AGY_INTERRUPTED_DRAFT.replace("do instead?", "do instead?\n  is what the footer printed.")
    assert not runtime.classify(text).ends_turn


@pytest.mark.parametrize("keys", ["enter Select  esc Cancel", "enter Select  es"])  # a narrow pane cuts it short
def test_the_rewind_menu_is_a_dialog_without_choices_to_press(runtime: Runtime, keys: str) -> None:
    found = runtime.classify(screens.AGY_REWIND.replace("enter Select  esc Cancel", keys))
    assert (found.state, found.rule, found.kind) == (AgentState.NEEDS_ANSWER, "rewind-menu", "dialog")
    assert found.detail == "Rewind Conversation (chat only)"
    assert found.menu is None


@pytest.mark.parametrize(
    "text",
    [
        screens.AGY_REWIND + f"\n{screens.RULE}\n>\n{screens.RULE}\n? for shortcuts",
        "> explain\n" + "Rewind Conversation\n",
    ],
)
def test_a_closed_or_quoted_rewind_menu_is_no_dialog(runtime: Runtime, text: str) -> None:
    assert runtime.classify(text).rule != "rewind-menu"
