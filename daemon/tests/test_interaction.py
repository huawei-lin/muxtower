"""A live interaction area (`[interaction]`, `runtimes/interaction.py`): a dialog at the bottom of the screen needs
the owner even where no rule knows it and its choices cannot all be read; wherever the cursor is, it stays so; a
cursor row of a dialog is never taken for the input box; and quoted footers, menus and the status bar make none."""

import logging
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from muxtower.runtimes.interaction import Interaction, InteractionConfig
from muxtower.runtimes.models import DIALOG, PANEL, AgentState
from muxtower.runtimes.spec import INTERACTION_RULE, Runtime, load_runtimes
from tests import screens

if TYPE_CHECKING:
    from fastapi import FastAPI

    from tests.fakes import FakeTmux

CLAUDE = load_runtimes(None)["claude-code"]
FOOTER = CLAUDE.interaction
CURSOR = "❯"


def at_choice(screen: str, n: int) -> str:
    """`screen` with the cursor moved to its choice numbered `n` (indent kept, as Claude Code draws it)."""
    out = []
    for line in screen.splitlines():
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if stripped.startswith(CURSOR + " "):
            line = " " * indent + "  " + stripped[2:]
            indent += 2
            stripped = stripped[2:]
        if stripped.startswith(f"{n}. "):
            line = " " * max(indent - 2, 0) + CURSOR + " " + stripped
        out.append(line)
    return "\n".join(out) + "\n"


def choices_of(screen: str) -> int:
    return sum(1 for line in screen.splitlines() if line.lstrip(f" {CURSOR}")[:3].rstrip(". ").isdigit())


ASKS = {
    "wide": screens.ASK_TABS_WIDE,
    "narrow": screens.ASK_TABS_NARROW,
    "multi": screens.ASK_TABS_MULTI,
    "submit": screens.ASK_TABS_SUBMIT,
    "tall": screens.ASK_TABS_TALL,
    "tall+status (assumed)": screens.ASK_TABS_TALL_STATUS,
    "chat about this (assumed)": screens.ASK_CHAT_ABOUT_THIS,
}


@pytest.mark.parametrize("name", list(ASKS))
def test_every_cursor_position_of_a_question_needs_the_owner_and_is_followed(name: str) -> None:
    screen = ASKS[name]
    for n in range(1, choices_of(screen) + 1):
        moved = at_choice(screen, n)
        found = CLAUDE.classify(moved)
        assert found.state == AgentState.NEEDS_ANSWER, (name, n, found.rule)
        assert found.menu is not None and found.menu.options[found.menu.cursor].key == str(n), (name, n)
        assert CLAUDE.box_at(moved.rstrip().splitlines()) is None and CLAUDE.typed_in(moved) is None, (name, n)


def test_the_free_text_row_with_text_in_it_still_needs_the_owner() -> None:
    found = CLAUDE.classify(screens.ASK_TABS_TYPED)
    assert found.state == AgentState.NEEDS_ANSWER and found.menu is not None
    assert found.menu.options[found.menu.cursor].label == "先写一段说明"


def test_what_the_generic_rules_miss_is_told_by_the_interaction_area() -> None:
    """The status bar under the footer: the footer is no last line, and option 1 is far from the bottom."""
    found = CLAUDE.classify(at_choice(screens.ASK_TABS_TALL_STATUS, 1))
    assert (found.state, found.rule, found.kind) == (AgentState.NEEDS_ANSWER, INTERACTION_RULE, DIALOG)
    assert [o.key for o in found.options] == ["1", "2", "3", "4", "5"] and found.menu and found.menu.cursor == 0


def test_a_dialog_whose_choices_cannot_be_read_still_needs_the_owner() -> None:
    found = CLAUDE.classify(screens.UNKNOWN_DIALOG_STATUS)
    assert (found.state, found.rule, found.kind, found.options) == (
        AgentState.NEEDS_ANSWER,
        INTERACTION_RULE,
        DIALOG,
        [],
    )
    assert found.detail == "Name the new worktree"


def test_choices_come_only_from_the_live_block() -> None:
    found = CLAUDE.classify(screens.OLD_LIST_ABOVE_UNKNOWN_DIALOG)
    assert (found.state, found.rule, found.options) == (AgentState.NEEDS_ANSWER, INTERACTION_RULE, [])


def test_a_scroll_hint_between_the_list_and_its_footer_leaves_the_list_live() -> None:
    lines = at_choice(screens.ASK_TABS_TALL_STATUS, 1).rstrip().splitlines()
    menu = CLAUDE._live_menu(lines)
    assert menu is not None and menu.cursor == 0 and len(menu.options) == 5


def test_a_footer_under_the_box_is_logged_once_by_its_keys(caplog: pytest.LogCaptureFixture) -> None:
    """So a status-bar hint not yet known shows in the log, not as a prompt that never ends; no screen text."""
    runtime = load_runtimes(None)["claude-code"]  # its own once-flag
    rule = "─" * 60
    screen = f"{rule}\n❯ 4. secret plan for Example Corp\n{rule}\n  enter to select · ctrl+x to quit\n"
    with caplog.at_level(logging.INFO, logger="muxtower.runtimes"):
        for _ in range(3):
            assert runtime.box_at(screen.rstrip().splitlines()) is None
    said = [r.getMessage() for r in caplog.records if "footer under the box" in r.getMessage()]
    assert said == ["runtime claude-code: footer under the box, read as a dialog: enter, ctrl+x"]
    assert "secret" not in caplog.text and "select" not in caplog.text


def test_the_multi_select_s_own_row_is_a_choice_and_wrapped_cjk_joins_without_a_space() -> None:
    labels = [o.label for o in CLAUDE.classify(screens.ASK_TABS_MULTI).options]
    assert labels == ["[ ] 暗色模式 跟随系统设置", "[✔] 离线缓存 缓存最近打开的页面", "[ ] 语音输入 需要麦克风权限",
                      "[ ] Type something else", "Next"]  # fmt: skip
    first = CLAUDE.classify(screens.ASK_TABS_NARROW).options[0].label
    assert (
        first
        == "预发布环境 与生产配置一致，数据为虚构样例，适合最终验证；需要大约二十分钟准备时间，期间不能部署其他分支。"
    )
    wide = CLAUDE.classify(screens.ASK_TABS_WIDE).options[0].label
    assert wide.endswith("期间不能部署其他分支。")


@pytest.mark.parametrize(
    ("screen", "state"),
    [
        (screens.IDLE_QUOTING_FOOTERS, AgentState.IDLE),  # quoted footers and menus above the box
        (screens.TRANSCRIPT_VIEW, AgentState.IDLE),  # its own view, which ends with its own status line
        (screens.STATUS_BAR_ONLY, AgentState.BUSY),
        (screens.IDLE_BOX, AgentState.IDLE),
        (screens.BUSY_BOX, AgentState.BUSY),
    ],
)
def test_quoted_footers_menus_and_the_status_bar_make_no_dialog(screen: str, state: AgentState) -> None:
    found = CLAUDE.classify(screen)
    assert found.state == state and found.rule != INTERACTION_RULE


def test_a_quoted_menu_above_work_is_no_live_interaction_area() -> None:
    """With no box, a menu a reply quotes, work under it. The older `dialog-menu` rule still takes this screen for a
    dialog (its 12 lines are anywhere): the interaction area does not, and `dialog-menu` folds into it later."""
    lines = screens.BUSY_QUOTING_MENU_NO_BOX.rstrip().splitlines()
    assert CLAUDE._live_menu(lines) is None and FOOTER.footer_line(lines) is None
    assert CLAUDE._interaction(screens.BUSY_QUOTING_MENU_NO_BOX, lines, True) is None


@pytest.mark.parametrize("panel", [screens.PANEL_CONFIG, screens.PANEL_STATUS, screens.PANEL_PERMISSIONS])
def test_the_agent_s_own_panels_stay_panels(panel: str) -> None:
    found = CLAUDE.classify(panel)
    assert found.kind == PANEL and found.state == AgentState.IDLE


@pytest.mark.parametrize("status", screens.BOX_STATUS_BARS)
def test_the_input_box_is_found_over_every_status_bar(status: str) -> None:
    rule = "─" * 60
    for typed in ("", "fix the flaky test", "1. first do this"):
        screen = f"● Done.\n\n{rule}\n❯ {typed}\n{rule}\n{status}\n"
        lines = screen.rstrip().splitlines()
        assert CLAUDE.box_at(lines) == 2, status
        assert not FOOTER.is_footer(status), status
        assert CLAUDE.typed_in(screen) == typed, status
        assert CLAUDE.classify(screen).state in (AgentState.IDLE, AgentState.BUSY), status


@pytest.mark.parametrize(
    "line",
    [
        "↑/↓ to navigate · ←/→ to switch · enter to select · esc to cancel",
        "←/→ to switch · enter to select · esc to cancel",
        "enter to select · esc to cancel",
        "enter to submit · ctrl+g to edit in nano · esc to cancel",
        "Enter to select · Tab/Arrow keys to navigate · Esc to cancel",
        "↓ to navigate · ↑ to switch tabs · Esc to go back",
        "s to use this session only · Enter to save · Esc to cancel",
        "Esc to cancel",
    ],
)
def test_a_footer_is_key_hints_only(line: str) -> None:
    assert FOOTER.is_footer(line) and FOOTER.is_footer("  " + line)


@pytest.mark.parametrize(
    "line",
    [
        "Press enter to select a file in the list",
        "esc to interrupt",
        "⏵⏵ auto mode on (shift+tab to cycle) · ← for agents",
        "Showing detailed transcript · ctrl+o to toggle",
        "enter to select · and then some prose",
        "· enter to select",
        "",
    ],
)
def test_prose_and_the_status_bar_are_no_footer(line: str) -> None:
    assert not FOOTER.is_footer(line)


def test_a_wrapped_footer_counts_only_as_a_whole_of_hints() -> None:
    wrapped = ["  Pick one", "", "  ←/→ to switch · enter to", "  select · esc to cancel"]
    assert FOOTER.footer_line(wrapped) == 2
    prose = ["  Pick one", "", "  Some words about it, then", "  enter to select · esc to cancel"]
    assert FOOTER.footer_line(prose) == 3  # the hint line alone is the footer; the prose above is not part of it
    assert not FOOTER.is_footer("Some words about it, then enter to select · esc to cancel")


def test_only_the_bottom_counts() -> None:
    lines = ["  enter to select · esc to cancel", "", "● And then the agent went on", "  with more output"]
    assert FOOTER.footer_line(lines) is None
    under = ["  enter to select · esc to cancel", *["  ⏵⏵ auto mode on"] * 7]
    assert FOOTER.footer_line(under) is None  # more than bottom_lines under it


def test_a_runtime_without_the_table_is_unchanged() -> None:
    for name, runtime in load_runtimes(None).items():
        if name != "claude-code":
            assert not runtime.interaction.declared and not runtime.footer_guard, name
    assert CLAUDE.footer_guard


def test_a_bad_pattern_goes_alone(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.ERROR):
        said = Interaction("demo", InteractionConfig(hints=["(", r"(?i:enter)[ \t]+to[ \t]+\w+"], chrome=["["]))
    assert len(said.hints) == 1 and said.chrome == [] and said.is_footer("enter to select")
    assert "interaction.hints[0]" in caplog.text and "interaction.chrome[0]" in caplog.text


def test_an_owners_file_adds_hints_and_a_bad_one_is_dropped(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    (tmp_path / "claude-code.toml").write_text(
        'name = "claude-code"\n[interaction]\nhints = ["(", "[a-z]+ to go"]\nbottom_lines = 3\n'
    )
    with caplog.at_level(logging.ERROR):
        runtime: Runtime = load_runtimes(tmp_path)["claude-code"]
    said = runtime.config.interaction
    assert (
        said.bottom_lines == 3 and "[a-z]+ to go" in said.hints and said.hints[0] == CLAUDE.config.interaction.hints[0]
    )
    assert runtime.interaction.is_footer("enter to select") and runtime.interaction.is_footer("sure to go")
    assert "interaction.hints" in caplog.text


def test_the_monitor_says_since_when_the_box_shows(app: "FastAPI", tmux: "FakeTmux") -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.IDLE_BOX
    app.state.monitor.tick()
    record = app.state.sessions.repo.list()[0]
    first = app.state.sessions.live_of(record.id).screen
    assert first.classification.box_shown is True and first.box_since is not None
    pane.screen = screens.IDLE_BOX.replace("12s", "13s")  # redrawn, the box still there
    app.state.monitor.tick()
    assert app.state.sessions.live_of(record.id).screen.box_since == first.box_since
    pane.screen = screens.ASK_TABS_NARROW
    app.state.monitor.tick()
    shown = app.state.sessions.live_of(record.id).screen
    assert shown.classification.box_shown is False and shown.box_since is None
