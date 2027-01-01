import logging
from importlib import resources
from pathlib import Path

from pytest import LogCaptureFixture

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import left_of_preview, load_runtimes
from tests import screens


def claude():  # type: ignore[no-untyped-def]
    return load_runtimes(None)["claude-code"]


def test_default_rules_classify_known_screens() -> None:
    rt = claude()
    assert rt.classify(screens.PERMISSION).state == AgentState.NEEDS_PERMISSION
    assert rt.classify(screens.QUESTION).state == AgentState.NEEDS_ANSWER
    assert rt.classify(screens.PLAN).state == AgentState.PLAN_REVIEW
    assert rt.classify(screens.BUSY).state == AgentState.BUSY
    idle = rt.classify(screens.IDLE)
    assert idle.state == AgentState.IDLE and idle.rule is None


def test_working_is_read_at_the_bottom_not_in_the_conversation() -> None:
    rt = claude()
    assert rt.classify(screens.WORKING_NARROW).state == AgentState.BUSY  # the hint cut short
    assert rt.classify(screens.WORKING_NARROW.replace("✢ Misting…", "✻ Worked")).state == AgentState.BUSY
    assert rt.classify(screens.DONE_QUOTING).state == AgentState.IDLE
    codex = load_runtimes(None)["codex"]
    quoted = "Codex says esc to interrupt while it works.\n" + "\n".join(f"line {n}" for n in range(45))
    assert codex.classify(quoted + "\n" + screens.CODEX_IDLE).state == AgentState.IDLE
    # Even a short final reply mentioning "esc to interrupt" right above the composer must stay idle.
    short_quoted = '• Fixed the rule matching "esc to interrupt" in replies.\n\n' + screens.CODEX_IDLE
    assert codex.classify(short_quoted).state == AgentState.IDLE


def test_options_are_parsed_and_broader_approval_preferred() -> None:
    rt = claude()
    result = rt.classify(screens.PERMISSION)
    assert [o.key for o in result.options] == ["1", "2", "3"]
    assert result.deliver_after
    broad = rt.classify("Do you want to sign in?\n ❯ 1. Yes\n   2. No")
    assert broad.rule == "tool-permission-generic" and not broad.deliver_after
    assert rt.choose_option(AgentState.NEEDS_PERMISSION, result.options) == "2"
    assert rt.choose_option(AgentState.PLAN_REVIEW, rt.classify(screens.PLAN).options) == "1"
    assert rt.choose_option(AgentState.NEEDS_ANSWER, rt.classify(screens.QUESTION).options) is None
    tip = rt.classify(screens.AUTO_MODE_TIP)
    assert tip.options[0].label == "Yes" and rt.choose_option(tip.state, tip.options) is None


def test_named_tip_is_a_question_and_the_composer_is_not_a_menu() -> None:
    result = claude().classify(screens.AUTO_MODE_TIP)
    assert result.state == AgentState.NEEDS_ANSWER and result.rule == "teach-auto-mode" and result.kind == "dialog"
    assert result.detail == "Teach auto mode about your environment?"
    assert [o.label for o in result.options] == ["Yes", "Not now", "Don't show again"]
    assert claude().parse_menu(screens.IDLE) is None


def test_unnumbered_menu_is_navigated_with_arrows() -> None:
    rt = claude()
    result = rt.classify(screens.TRUST)
    assert result.state == AgentState.NEEDS_TRUST
    assert [o.label for o in result.options] == ["No, exit", "Yes, I trust this folder"]
    assert result.menu and result.menu.cursor == 0
    assert rt.choose_option(result.state, result.options) is None  # trusting is never picked for the owner
    assert [s.key for s in rt.select_steps(result.menu, "2")] == ["Down", "Enter"]


def test_wrapped_labels_and_custom_cursor(tmp_path: Path) -> None:
    (tmp_path / "x.toml").write_text('name = "x"\nbinary = "x"\n[menu]\ncursor = ">"\n')
    rt = load_runtimes(tmp_path)["x"]
    menu = rt.parse_menu("Pick one\n    first\n  > second choice that is long\n      and wraps here\n    third\n")
    assert menu and [o.label for o in menu.options] == ["first", "second choice that is long and wraps here", "third"]
    assert menu.cursor == 1


def test_mid_word_wrap_at_full_width_is_joined_without_a_space() -> None:
    width = 35
    screen = (
        "─" * width + "\n"  # the separator spans the screen width
        " ❯ 1. Yes\n"
        "   2. Yes, and always allow access to\n"
        "      /tmp/a-very-long-path/that-is\n"  # one token, exactly full width: split mid-word
        "      -longer-than-a-line from here\n"
        "   3. Yes, and switch to auto\n"
        "      mode for these\n"
        "   4. No\n"
    )
    menu = claude().parse_menu(screen)
    assert menu and [o.label for o in menu.options] == [
        "Yes",
        "Yes, and always allow access to /tmp/a-very-long-path/that-is-longer-than-a-line from here",
        "Yes, and switch to auto mode for these",
        "No",
    ]


def test_full_width_line_that_ends_on_a_word_keeps_the_space() -> None:
    screen = "─" * 36 + "\n ❯ 1. Yes\n   2. Yes, and switch to auto mode ·\n      auto mode handles these\n   3. No\n"
    menu = claude().parse_menu(screen)
    assert menu and menu.options[1].label == "Yes, and switch to auto mode · auto mode handles these"


def test_user_file_replaces_builtin_and_bad_rule_is_ignored(tmp_path: Path, caplog: LogCaptureFixture) -> None:
    (tmp_path / "claude-code.toml").write_text(
        'replace = true\nname = "claude-code"\nbinary = "claude"\n[[rules]]\nname = "custom"\nstate = "busy"\n'
        'pattern = "WORKING"\n'
    )
    (tmp_path / "broken.toml").write_text(
        'name = "broken"\nbinary = "x"\n[[rules]]\nname="r"\nstate="busy"\npattern="("\n'
        '[[rules]]\nname="good"\nstate="idle"\npattern="waiting"\n'
    )
    runtimes = load_runtimes(tmp_path)
    assert runtimes["broken"].classify("waiting").rule == "good"
    assert "ignoring invalid rule 1 in runtime file broken.toml" in caplog.text
    rt = runtimes["claude-code"]
    assert rt.source == "user:claude-code.toml"
    assert rt.classify("WORKING").rule == "custom"
    assert rt.classify(screens.PERMISSION).state == AgentState.UNKNOWN  # builtin rules are gone


def test_a_user_file_replacing_a_shipped_runtime_says_so_once_with_what_it_leaves_out(
    tmp_path: Path, caplog: LogCaptureFixture
) -> None:
    (tmp_path / "claude-code.toml").write_text(
        'replace = true\nname = "claude-code"\nbinary = "claude"\n[[rules]]\nname = "workspace-trust"\n'
        'state = "needs_trust"\npattern = "trust"\n'
    )
    (tmp_path / "aider.toml").write_text('name = "aider"\nbinary = "aider"\n')
    with caplog.at_level(logging.WARNING, "muxtower.runtimes"):
        load_runtimes(tmp_path)
    [warning] = [r.getMessage() for r in caplog.records if "replaces the shipped runtime" in r.getMessage()]
    assert warning.startswith("claude-code.toml replaces the shipped runtime claude-code: it no longer gets")
    left_out = warning.split("left out, so off or default: ")[1].split(";")[0].split(", ")
    assert {"hooks", "approve", "context", "panel"} <= set(left_out)
    assert "rules" not in left_out and "label" not in left_out and "binary" not in left_out  # given, inherited
    lacks = warning.split("shipped rules it lacks: ")[1].split(", ")
    assert "tool-permission" in lacks and "workspace-trust" not in lacks


def test_a_full_copy_that_replaces_a_shipped_runtime_is_only_told_it_gets_no_updates(
    tmp_path: Path, caplog: LogCaptureFixture
) -> None:
    shipped = resources.files("muxtower.runtimes") / "defaults" / "codex.toml"
    (tmp_path / "codex.toml").write_text("replace = true\n" + shipped.read_text())
    with caplog.at_level(logging.WARNING, "muxtower.runtimes"):
        load_runtimes(tmp_path)
    [warning] = [r.getMessage() for r in caplog.records if "replaces the shipped runtime" in r.getMessage()]
    assert warning == "codex.toml replaces the shipped runtime codex: it no longer gets the shipped file's updates"


def test_new_runtime_can_be_added(tmp_path: Path) -> None:
    (tmp_path / "aider.toml").write_text('name = "aider"\nbinary = "aider"\n')
    assert "aider" in load_runtimes(tmp_path)


def test_codex_dialogs_are_classified_and_approved_once() -> None:
    rt = load_runtimes(None)["codex"]
    command = rt.classify(screens.CODEX_COMMAND)
    assert command.state == AgentState.NEEDS_PERMISSION and [o.key for o in command.options] == ["1", "2", "3"]
    assert rt.choose_option(command.state, command.options) == "1"  # not "don't ask again"
    assert rt.classify(screens.CODEX_EDITS).state == AgentState.NEEDS_PERMISSION
    question = rt.classify(screens.CODEX_QUESTION)
    assert question.state == AgentState.NEEDS_ANSWER and rt.choose_option(question.state, question.options) is None
    assert rt.classify(screens.CODEX_WORKING).state == AgentState.BUSY
    assert rt.classify(screens.CODEX_IDLE).state == AgentState.IDLE
    trust = rt.classify(screens.CODEX_TRUST)
    assert trust.state == AgentState.NEEDS_TRUST and rt.choose_option(trust.state, trust.options) is None


def test_codex_plan_error_and_interrupt_screens() -> None:
    rt = load_runtimes(None)["codex"]
    plan = rt.classify(screens.CODEX_PLAN)
    assert plan.state == AgentState.PLAN_REVIEW and [o.key for o in plan.options] == ["1", "2", "3"]
    assert rt.choose_option(plan.state, plan.options) == "1"  # not "clear context and implement"
    assert rt.classify(screens.CODEX_ERROR).state == AgentState.ERROR
    assert rt.classify(screens.CODEX_INTERRUPTED).state == AgentState.IDLE  # interrupting is not failing
    older = screens.CODEX_ERROR.replace(
        "› Ask Codex", "\n".join(f"  later line {n}" for n in range(8)) + "\n› Ask Codex"
    )
    assert rt.classify(older).state == AgentState.IDLE  # a failure scrolled up does not hold the session
    assert rt.classify(screens.CODEX_ERROR + "\n• Working (3s • esc to interrupt)").state == AgentState.BUSY
    assert set(rt.config.auto_approve_states) == {AgentState.NEEDS_PERMISSION}  # trust: the owner's


def test_codex_permission_tool_and_rate_limit_dialogs() -> None:
    rt = load_runtimes(None)["codex"]
    permissions = rt.classify(screens.CODEX_PERMISSIONS)
    assert permissions.state == AgentState.NEEDS_PERMISSION
    assert rt.choose_option(permissions.state, permissions.options) == "1"  # for this turn, not the session
    tool = rt.classify(screens.CODEX_APP_TOOL)
    assert tool.state == AgentState.NEEDS_PERMISSION
    assert rt.choose_option(tool.state, tool.options) == "1"  # run it once, not "remember"
    limit = rt.classify(screens.CODEX_RATE_LIMIT)
    assert limit.state == AgentState.NEEDS_ANSWER and rt.choose_option(limit.state, limit.options) is None


def test_trust_dialogs_are_found_below_a_long_conversation() -> None:
    rt = claude()
    for screen in (screens.TRUST, screens.MCP_TRUST):
        assert rt.classify(screens.LONG_IDLE + screen).state == AgentState.NEEDS_TRUST


def test_every_default_rule_reads_a_big_screen_in_linear_time() -> None:
    """Each pane is classified every second: a rule that backtracks over the whole screen from every position
    (an unanchored lookahead with DOTALL) took 40-115 ms on 10 000 characters and kept a core busy."""
    import time

    for runtime in load_runtimes(None).values():
        for rule, pattern in runtime.rules:
            took = []
            for _ in range(3):
                started = time.perf_counter()
                pattern.search(screens.LONG_IDLE)
                took.append(time.perf_counter() - started)
            assert min(took) < 0.005, f"{runtime.name}:{rule.name} took {min(took) * 1000:.1f} ms"


def test_an_unanchored_lookahead_is_refused(tmp_path: Path) -> None:
    (tmp_path / "slow.toml").write_text(
        'name = "slow"\nbinary = "slow"\n[[rules]]\nname = "x"\nstate = "needs_trust"\npattern = \'(?=.*a)(?=.*b)\'\n'
    )
    assert not load_runtimes(tmp_path)["slow"].rules


def test_a_dialog_s_words_above_the_input_box_are_no_dialog() -> None:
    """Quoted in a diff or a reply, a dialog's words must not make a session wait on the owner: the app
    would offer Deny (Esc), which interrupts it."""
    rt = claude()
    assert rt.classify(screens.BUSY_QUOTING_DIALOG).state == AgentState.BUSY
    idle = rt.classify(screens.IDLE_QUOTING_DIALOG)
    assert idle.state == AgentState.IDLE and idle.rule is None
    codex = load_runtimes(None)["codex"].classify(screens.CODEX_IDLE_QUOTING)
    assert codex.state == AgentState.IDLE and codex.rule is None
    for dialog in (screens.TRUST, screens.MCP_TRUST, screens.PERMISSION, screens.QUESTION):  # still dialogs
        assert rt.classify(screens.LONG_IDLE.rsplit(">", 1)[0] + dialog).state in (
            AgentState.NEEDS_TRUST, AgentState.NEEDS_PERMISSION, AgentState.NEEDS_ANSWER,
        )  # fmt: skip


def test_only_the_error_a_turn_ended_on_is_an_error() -> None:
    rt = claude()
    assert rt.classify(screens.API_ERROR).state == AgentState.ERROR
    idle = rt.classify(screens.ERROR_SCROLLED_UP)
    assert idle.state == AgentState.IDLE and idle.rule is None
    assert rt.classify(screens.LONG_IDLE.rsplit(">", 1)[0] + screens.API_ERROR).state == AgentState.ERROR


def test_the_first_bypass_start_waits_for_the_owner_not_idle() -> None:
    rt = load_runtimes(None)["claude-code"]
    result = rt.classify(screens.BYPASS_CONFIRM)
    assert (result.state, result.rule) == (AgentState.NEEDS_TRUST, "bypass-mode-confirm")
    assert [o.label for o in result.options] == ["No, exit", "Yes, I accept"]
    assert rt.choose_option(result.state, result.options) is None  # accepting is the owner's choice
    assert [s.key for s in rt.select_steps(result.menu, "2")] == ["Down", "Enter"]


def test_menu_beside_a_preview_keeps_only_its_own_column() -> None:
    menu = claude().parse_menu(screens.CLAUDE_QUESTION_PREVIEWS)
    assert menu and [o.label for o in menu.options] == [
        "Accent bar + tint (Recommended)",
        "Solid accent row",
        "Outline card",
        "Type something.",
    ]
    assert menu.cursor == 0


def test_a_frame_of_its_own_is_no_preview() -> None:
    lines = ["  ┌──────┐", "  │ box  │", "  └──────┘"]
    assert left_of_preview(lines) == lines


def test_login_code_cue_quoted_above_the_input_box_is_not_a_dialog() -> None:
    rt = claude()
    for screen in (screens.LOGIN_CODE, screens.ONBOARD_CODE):
        found = rt.classify(screen)
        assert found.rule == "login-code" and found.takes_text and found.login
        assert not rt.classify(screen + "\n\n" + screens.IDLE).takes_text


def test_both_login_selectors_are_marked_as_authentication() -> None:
    rt = claude()
    for screen in (screens.FIRST_LOGIN, screens.LOGIN_SELECT):
        found = rt.classify(screen)
        assert found.rule == "first-start-login" and found.login and not found.takes_text
        assert len(found.options) == 3


def test_invalid_text_dialog_rules_leave_the_rest_of_the_runtime_enabled(
    tmp_path: Path, caplog: LogCaptureFixture
) -> None:
    (tmp_path / "custom.toml").write_text(
        """
name = "custom"
binary = "custom"
[[rules]]
name = "bad-flag"
state = "needs_answer"
takes_text = "yes"
pattern = "invalid field"
[[rules]]
name = "bad-pattern"
state = "needs_answer"
takes_text = true
pattern = "("
[[rules]]
name = "text-field"
state = "needs_answer"
takes_text = true
pattern = "^Your answer:"
"""
    )
    rt = load_runtimes(tmp_path)["custom"]
    assert len(rt.rules) == 1
    assert rt.classify("Your answer:").takes_text
    assert caplog.text.count("ignoring invalid rule") == 2


def test_an_mcp_env_template_that_cannot_be_merged_is_turned_off_and_the_rest_kept(
    tmp_path: Path, caplog: LogCaptureFixture
) -> None:
    (tmp_path / "opencode.toml").write_text(
        'name = "opencode"\nbinary = "opencode"\n'
        '[mcp_env]\nGOOD = "{mcp_url}"\nBROKEN = "{ \\"mcp\\": "\nFLAT = \'{"mcp": "{mcp_url}"}\'\n'
        '[mcp_env_merge]\nBROKEN = "mcp"\nFLAT = "mcp"\nMISSING = "mcp"\n'
    )
    config = load_runtimes(tmp_path)["opencode"].config
    shipped = load_runtimes(None)["opencode"].config
    assert config.mcp_env == {**shipped.mcp_env, "GOOD": "{mcp_url}"}  # merged per variable, the bad ones gone
    assert config.mcp_env_merge == shipped.mcp_env_merge
    assert config.prompt_args == ["--prompt={prompt}"]  # the shipped one
    for key in ("BROKEN", "FLAT", "MISSING"):
        assert f"ignoring mcp_env {key} in runtime file opencode.toml" in caplog.text


def test_the_shipped_mcp_env_templates_can_be_merged(caplog: LogCaptureFixture) -> None:
    config = load_runtimes(None)["opencode"].config
    assert set(config.mcp_env_merge) == {"OPENCODE_CONFIG_CONTENT"} <= set(config.mcp_env)
    assert "ignoring" not in caplog.text


def test_prompt_args_without_the_prompt_are_turned_off(tmp_path: Path, caplog: LogCaptureFixture) -> None:
    (tmp_path / "acme.toml").write_text('name = "acme"\nbinary = "acme"\nprompt_args = ["--prompt"]\n')
    assert load_runtimes(tmp_path)["acme"].config.prompt_args == []
    assert "ignoring prompt_args in runtime file acme.toml" in caplog.text


def test_opencode_s_fallback_screens_are_classified() -> None:
    rt = load_runtimes(None)["opencode"]
    assert rt.classify(screens.OPENCODE_START).state == AgentState.IDLE  # its box mid-screen
    assert rt.classify(screens.OPENCODE_IDLE).state == AgentState.IDLE  # an empty box, no placeholder
    assert rt.classify(screens.OPENCODE_WORKING).state == AgentState.BUSY  # "ctrl+p commands" there too
    permission = rt.classify(screens.OPENCODE_PERMISSION)
    assert permission.state == AgentState.NEEDS_PERMISSION
    assert permission.detail == "$ ls -la"  # what it would run; no options: they show only in colour
    assert not permission.options
    for screen in (screens.OPENCODE_START, screens.OPENCODE_IDLE, screens.OPENCODE_WORKING):
        assert not rt.classify(screen).box_missing
    assert rt.classify(screens.OPENCODE_PERMISSION).box_missing  # its box replaces the input box
    assert rt.classify("a shell, not OpenCode\n$ ").state == AgentState.UNKNOWN  # default_state
    # The words far up, in what the agent says while it works (a 403 explained): not its prompt.
    quoted = "  The API answered 403: Permission required for this bucket.\n" + "\n" * 14 + screens.OPENCODE_WORKING
    assert rt.classify(quoted).state == AgentState.BUSY


def test_opencode_links_to_its_server_and_escalates_its_stop() -> None:
    config = load_runtimes(None)["opencode"].config
    assert config.server is not None and config.server.protocol == "opencode"
    assert config.server.args == ["--port", "0", "--hostname", "127.0.0.1"]
    assert config.stop is not None and config.stop.escalate
    assert not config.linked_thread  # a linked server's session is no Codex shared thread (nor Remote Control)
    assert config.transcript == "opencode-db" and not config.hooks
    assert config.slash_via_terminal  # its /compact, /new are its TUI's
    assert not load_runtimes(None)["claude-code"].config.slash_via_terminal
    assert config.resume == ["--session"]  # started again on its own conversation (`ses_…`)


def test_background_tasks_are_read_from_status_area_across_runtimes(tmp_path: Path) -> None:
    cc = claude()
    assert cc.background_tasks_of(screens.DONE_QUOTING) == ["1 shell"]
    assert cc.background_tasks_of(screens.STATUS_BAR_ONLY) == ["1 shell"]
    assert cc.background_tasks_of(screens.BUSY_BOX) == []
    multi_cc = (
        "──────────────────────────────────────────────────\n"
        "❯ check\n"
        "  2 tasks\n"
        "──────────────────────────────────────────────────\n"
        "  ⏵⏵ auto mode on · 2 local agents · 1 shell · ↓ to manage\n"
    )
    assert cc.background_tasks_of(multi_cc) == ["2 local agents", "1 shell"]
    comma_cc = (
        "✻ Cooked for 1s · done 8:02 AM · 1 shell, 1 monitor still running\n"
        "──────────────────────────────────────────────────\n"
        "❯ how much longer\n"
        "──────────────────────────────────────────────────\n"
        "  ⏵⏵ auto mode on · 1 shell, 1 monitor · ↓ to manage\n"
    )
    assert cc.background_tasks_of(comma_cc) == ["1 shell", "1 monitor"]
    broad_cc = (
        "──────────────────────────────────────────────────\n"
        "❯ \n"
        "──────────────────────────────────────────────────\n"
        "  ⏵⏵ auto mode on · 1 background shell, 1 background monitor, 1 cron job, 2 subagents · ↓ to manage\n"
    )
    assert cc.background_tasks_of(broad_cc) == [
        "1 background shell",
        "1 background monitor",
        "1 cron job",
        "2 subagents",
    ]
    assert cc.background_tasks_keep_busy(["2 subagents"]) is True
    assert (
        cc.background_tasks_of(
            broad_cc.replace("1 background shell, 1 background monitor, 1 cron job, 2 subagents", "0 tasks")
        )
        == []
    )
    assert cc.config.background_tasks is not None and cc.config.background_tasks.keeps_busy is True
    # Text typed inside the prompt box or quoted above it is never taken as a live background task.
    draft_only = (
        "● Summary: 3 background tasks completed earlier.\n"
        "──────────────────────────────────────────────────\n"
        "❯ 2 tasks\n"
        "──────────────────────────────────────────────────\n"
        "  ⏵⏵ auto mode on (shift+tab to cycle)\n"
    )
    assert cc.background_tasks_of(draft_only) == []

    cx = load_runtimes(None)["codex"]
    assert cx.background_tasks_of(screens.CODEX_IDLE) == []
    assert cx.background_tasks_of(screens.CODEX_WORKING) == []
    assert cx.background_tasks_of("• 1 background terminal running · /ps to view\n› \n  gpt-5 · ~/repo\n") == [
        "1 background terminal running"
    ]
    assert cx.background_tasks_of("› \n  2 background terminals running · /ps to view\n") == [
        "2 background terminals running"
    ]
    assert cx.background_tasks_of("› \n  1 background terminal running, 1 subagent running · /ps to view\n") == [
        "1 background terminal running",
        "1 subagent running",
    ]
    assert cx.background_tasks_of("› \n  2 agents running · /ps to view\n") == ["2 agents running"]
    assert cx.background_tasks_of("› \n  0 background terminals running · /ps to view\n") == []
    assert cx.background_tasks_keep_busy(["2 agents running"]) is True
    assert cx.config.background_tasks is not None and cx.config.background_tasks.keeps_busy is True
    assert cx.background_tasks_of("1 background terminal running\n" + "\n" * 6 + "› \n  gpt-5 · ~/repo\n") == []

    # Custom runtime with per-line bullet tasks, selective keeps_busy_patterns, and a footer count fallback.
    (tmp_path / "tasks.toml").write_text(
        """
name = "tasks"
binary = "tasks"
prompt = '^─{8,}[^\\n]*\\n>[^\\n]*\\n─{8,}[^\\n]*(?:\\n[^\\n]*){0,12}\\Z'
[background_tasks]
lines = [
  '^[ \\t]*[●⏺○][ \\t]+((?:\\[\\d{2}:\\d{2}:\\d{2}\\][ \\t]+)?\\S[^\\n]*?\\b(?:running|waiting)\\b[^\\n]*)$',
  '^[ \\t]*[●⏺○][ \\t]+(Agent\\([^\\n]+\\)[ \\t]+·[ \\t]+\\S[^\\n]*)$',
]
fallback = ['[·|][ \\t]*([1-9]\\d*[ \\t]+(?:tasks?|subagents?)(?:\\(s\\))?)(?=[ \\t]*(?:[·|]|$))']
keeps_busy_patterns = ['^Agent\\(', '^[1-9]\\d*[ \\t]+subagents?(?:\\(s\\))?$']
last_lines = 10
"""
    )
    custom = load_runtimes(tmp_path)["tasks"]
    tray = (
        "  ● [09:00:00] quoted old task running\n"
        "──────────────────────────────────────────────────\n"
        ">\n"
        "──────────────────────────────────────────────────\n"
        "  ● [10:08:47] for host in host-a host-b m... running\n"
        "  ● [10:05:45] 16m timer running\n"
        "──────────────────────────────────────────────────\n"
        "? for shortcuts              auto · 2 task(s) · /tasks\n"
    )
    assert custom.background_tasks_of(tray) == [
        "[10:08:47] for host in host-a host-b m... running",
        "[10:05:45] 16m timer running",
    ]
    assert custom.background_tasks_keep_busy(custom.background_tasks_of(tray)) is False
    subagent_tray = (
        "──────────────────────────────────────────────────\n"
        ">\n"
        "──────────────────────────────────────────────────\n"
        "  ● Agent(self: Worker) · Model  Generating · 20m42s\n"
        "──────────────────────────────────────────────────\n"
        "? for shortcuts              auto · 1 subagent(s)\n"
    )
    sub_items = custom.background_tasks_of(subagent_tray)
    assert sub_items == ["Agent(self: Worker) · Model Generating · 20m42s"]
    assert custom.background_tasks_keep_busy(sub_items) is True
    collapsed_tray = (
        "──────────────────────────────────────────────────\n"
        ">\n"
        "──────────────────────────────────────────────────\n"
        "? for shortcuts              auto · 2 task(s) · 1 subagent(s) · /tasks\n"
    )
    collapsed_items = custom.background_tasks_of(collapsed_tray)
    assert collapsed_items == ["2 task(s)", "1 subagent(s)"]
    assert custom.background_tasks_keep_busy(collapsed_items) is True
    assert custom.background_tasks_keep_busy(["2 task(s)"]) is False


def test_goal_and_timers_with_other_status_entries() -> None:
    runtimes = load_runtimes(None)
    rule = "─" * 45
    agy = runtimes["antigravity"]
    screen = (
        f"  ● [01:00:00] 5m timer running\n{rule}\n>\n{rule}\n"
        "  ● Goal: Check “构建” 🛠️ running\n  ● [10:05:45] 16m timer running\n"
        f"  ● [10:06:45] 2s timer running\n{rule}\n? for shortcuts · 2 task(s)"
    )
    assert agy.footer_status(screen) == ("Check “构建” 🛠️ running", None)
    assert agy.background_tasks_of(screen) == ["[10:05:45] 16m timer running", "[10:06:45] 2s timer running"]
    mixed = screen + "\n  ● [10:06:46] pytest running\n  ● Agent(build) · Compiling"
    assert agy.background_tasks_of(mixed) == [
        "[10:05:45] 16m timer running",
        "[10:06:45] 2s timer running",
        "[10:06:46] pytest running",
        "Agent(build) · Compiling",
    ]
    assert agy.background_tasks_keep_busy(agy.background_tasks_of(mixed))
    assert not agy.background_tasks_keep_busy(agy.background_tasks_of(screen))
    narrow_wrapped = f"{rule}\n>\n{rule}\n  ● [11:57:36] very-long-command\n{rule}\n? for shortcuts\n1 task(s) · /tasks"
    assert agy.background_tasks_of(narrow_wrapped) == ["1 task(s)"]
    assert agy.config.busy_stale_hidden_seconds == 600
    assert agy.footer_status("  ● Goal: Old\n" + rule + "\n> /goal\n" + rule + "\n  /goal  Run a goal") == (None, None)
    assert agy.footer_status(f"{rule}\n> draft\n  ● Goal: draft continuation") == (None, None)
    assert runtimes["opencode"].footer_status(screen) == (None, None)
    cc = runtimes["claude-code"]
    counts = f"{rule}\n❯\n{rule}\n  1 timer · 2 cron jobs"
    assert cc.background_tasks_of(counts) == ["2 cron jobs"]
    assert cc.footer_status(counts) == (None, "1 timer")
    cx = runtimes["codex"]
    assert cx.footer_status("› \n  2 timers running · /ps to view") == (None, "2 timers running")
    for rt in (cc, cx):
        assert rt.footer_status("2 timers running") == (None, None)
        assert rt.background_tasks_of("2 timers running") == []


def test_parse_menu_merges_column_zero_wrapped_numbered_options() -> None:
    """Long numbered choices that soft-wrap to column 0 (e.g. CJK prose in a TUI without hanging indent)
    must stay part of the menu and never swallow an unrelated footer below a short option."""
    sep = "─" * 118
    # Codex cursor `›` and `>` (other_cursors): wrapped CJK option 1 + trailing blank lines from a tall pane.
    screen = (
        f"Question\n{sep}\n\n"
        "Question 1/4: Side chat 的底层回答方式希望采用哪种？\n\n"
        "> 1. (Recommended) 独立轻量 AI 对话：后端通过已登录的 Agent CLI（如 claude/codex 等，参考 summaries\n"
        "模式，不打断也不污染主 session）\n"
        "  2. 直接给当前 session 的 Agent 发旁路提问（如 /btw，取决于各 Agent 支持情况）\n"
        "  3. 在当前 session 旁新开一个完整的 muxtower 临时子会话\n"
        "  4. Write-in...\n\n"
        "  ↑/↓ Navigate · → Next · enter Select · esc Skip\n"
        "esc to cancel" + "\n" * 50
    )
    codex = load_runtimes(None)["codex"]
    menu = codex.parse_menu(screen)
    assert menu is not None and menu.cursor == 0
    assert [(o.key, o.label) for o in menu.options] == [
        (
            "1",
            "(Recommended) 独立轻量 AI 对话：后端通过已登录的 Agent CLI"
            "（如 claude/codex 等，参考 summaries 模式，不打断也不污染主 session）",
        ),
        ("2", "直接给当前 session 的 Agent 发旁路提问（如 /btw，取决于各 Agent 支持情况）"),
        ("3", "在当前 session 旁新开一个完整的 muxtower 临时子会话"),
        ("4", "Write-in..."),
    ]
    # Cursor on option 2 still walks up across option 1's column-0 wrapped continuation.
    screen_opt2 = screen.replace("> 1. ", "  1. ").replace("  2. ", "> 2. ")
    menu2 = codex.parse_menu(screen_opt2)
    assert menu2 is not None and menu2.cursor == 1 and len(menu2.options) == 4

    # A short final choice followed directly by a column-0 footer must not absorb the footer.
    short_menu = claude().parse_menu(f"{sep}\n❯ 1. Yes\n  2. No\nesc to cancel\n")
    assert short_menu is not None and [o.label for o in short_menu.options] == ["Yes", "No"]


def test_wrapped_watch_event_never_becomes_permission_or_menu_for_any_agent() -> None:
    """Across Claude Code and Codex: a long wrapped watch event quoting another session's permission
    prompt must never trigger needs_permission or turn wrapped prose lines into option buttons, whether
    it sits in a tall input box, below a markdown rule above the box, or on a screen without a box."""
    runtimes = load_runtimes(None)
    rule = "─" * 120

    cases = [
        (
            "claude-code",
            "❯ ",
            f"{rule}\n❯ {screens.WATCH_EVENT_WRAPPED}\n{rule}\n  ? for shortcuts\n",
            f"● Summary\n{rule}\n❯ {screens.WATCH_EVENT_WRAPPED}\n{rule}\n❯ \n{rule}\n  ? for shortcuts\n",
        ),
        (
            "codex",
            "› ",
            f"• Done.\n\n› {screens.WATCH_EVENT_WRAPPED}\n\n  gpt-5.5 default · ~/projects/web\n",
            f"• Done.\n\n› {screens.WATCH_EVENT_WRAPPED}\n\n"
            "› Ask Codex to do anything\n\n  gpt-5.5 default · ~/projects/web\n",
        ),
    ]
    for name, prefix, in_tall_box, above_box in cases:
        rt = runtimes[name]
        for label, screen in (("tall-box", in_tall_box), ("above-box", above_box)):
            res = rt.classify(screen)
            assert res.state == AgentState.IDLE, f"{name} ({label}) misclassified as {res.state} ({res.rule})"
            assert res.options == [], f"{name} ({label}) produced bogus options: {res.options}"
            assert rt.parse_menu(screen) is None, f"{name} ({label}) parsed bogus menu"

        # Even without an input box on screen, a wrapped multi-line user prompt is not an unnumbered menu.
        bare = f"{rule}\n{prefix}{screens.WATCH_EVENT_WRAPPED}\n"
        assert rt.parse_menu(bare) is None, f"{name} (bare) parsed wrapped prose as a menu"
        assert rt.classify(bare).state == AgentState.IDLE, f"{name} (bare) falsely matched a dialog rule"


def test_panel_dialog_menu_ignores_multiline_draft_in_input_box() -> None:
    """When a panel dialog sits above a multi-line draft in the input box, parse_menu reads only the panel."""
    rt = claude()
    sep = "─" * 48
    screen = screens.AUTO_MODE_TIP.replace(
        f"{sep}\n❯\n{sep}",
        f"{sep}\n❯ first line of draft\n  second line of draft\n{sep}",
    )
    res = rt.classify(screen)
    assert res.state == AgentState.NEEDS_ANSWER
    assert [o.label for o in res.options] == ["Yes", "Not now", "Don't show again"]
    menu = rt.parse_menu(screen)
    assert menu is not None and [o.label for o in menu.options] == ["Yes", "Not now", "Don't show again"]


def test_past_user_message_above_permission_dialog_never_masquerades_as_input_box() -> None:
    """With `tmux capture-pane -J`, blank lines hold trailing spaces: a past framed user prompt above a
    permission dialog's top divider must never match `prompt` as an input box and hide the dialog."""
    claude_rt = claude()
    rule = "─" * 60
    claude_screen = (
        f"{rule}   \n"
        "❯ clean the build dir\n"
        "          \n"
        "● Bash(rm -rf build/)\n"
        "          \n"
        f"{rule}\n"
        " Bash command\n"
        "   rm -rf build/\n"
        "\n"
        " Do you want to proceed?\n"
        " ❯ 1. Yes\n"
        "   2. Yes, allow rm commands during this session\n"
        "   3. No, and tell Claude what to do differently (esc)\n"
    )
    res = claude_rt.classify(claude_screen)
    assert res.state == AgentState.NEEDS_PERMISSION
    assert [o.key for o in res.options] == ["1", "2", "3"]

    codex_rt = load_runtimes(None)["codex"]
    codex_screen = "› run the tests\n          \n• Planning...\n          \n" + screens.CODEX_COMMAND
    codex_res = codex_rt.classify(codex_screen)
    assert codex_res.state == AgentState.NEEDS_PERMISSION
    assert [o.key for o in codex_res.options] == ["1", "2", "3"]


def test_codex_prompt_detected_with_wrapped_footer_and_multiline_draft() -> None:
    codex = load_runtimes(None)["codex"]
    rule = "─" * 60
    # Wrapped 2-line status bar pushes `›` to 5 lines from bottom (past the old prompt_last_lines = 4).
    wrapped_footer = (
        "› earlier question\n"
        "• Done.\n\n"
        f"{rule}\n"
        "› Ask Codex to do anything\n"
        f"{rule}\n"
        "  GPT-6.3-Astra high · ~/projects/muxtower_dev · /home/huaweilin/projects/muxtower_dev/\n"
        "  INCIDENT_REPORT_2026-…\n"
        "  ← for agents · ? for shortcuts                                ⚠ 4 warnings · f2 to view\n"
    )
    lines = wrapped_footer.rstrip().splitlines()
    assert codex.box_at(lines) == len(lines) - 5
    cls = codex.classify(wrapped_footer)
    assert cls.state == AgentState.IDLE and not cls.box_missing and cls.box_shown

    # Wrapped 2-line draft + wrapped footer (6 lines from bottom) still anchors to the real composer.
    draft_screen = wrapped_footer.replace("› Ask Codex to do anything", "› first line\n  second line")
    dlines = draft_screen.rstrip().splitlines()
    assert codex.box_at(dlines) == len(dlines) - 6
    assert not codex.classify(draft_screen).box_missing

    # Earlier scrollback `›` above a dialog must never shadow the dialog.
    dialog_after_prompt = "› run pytest\n\n" + screens.CODEX_PERMISSIONS
    assert codex.box_at(dialog_after_prompt.rstrip().splitlines()) is None
    assert codex.classify(dialog_after_prompt).state == AgentState.NEEDS_PERMISSION


def test_codex_0179_footer_working_hint_and_negative_guards() -> None:
    codex = load_runtimes(None)["codex"]
    rule = "─" * 60
    for footer in (
        "  ← for agents · esc to interrupt · ? for shortcuts            ⚠ 4 warnings · f2 to view",
        "  esc to interrupt",
        "  esc twice to interrupt",
        "  tab to queue · esc to inter…",
    ):
        screen = (
            "› discuss v5\n\n"
            "• Streaming a long reply...\n\n"
            f"{rule}\n"
            "› Ask Codex to do anything\n"
            f"{rule}\n"
            "  GPT-6.3-Astra high · ~/projects/FlowJEPA · V5\n"
            f"{footer}\n"
        )
        cls = codex.classify(screen)
        assert (cls.state, cls.rule) == (AgentState.BUSY, "working-hint"), footer

    # A thread title or reply mentioning "esc to interrupt" must stay IDLE.
    title_mention = (
        "› Fix esc to interrupt bug\n\n"
        '• Fixed the rule matching "esc to interrupt" in replies.\n\n'
        f"{rule}\n"
        "› Ask Codex to do anything\n"
        f"{rule}\n"
        "  GPT-6.3-Astra high · ~/projects/muxtower · Fix esc to interrupt bug\n"
        "  ← for agents · ? for shortcuts\n"
    )
    assert codex.classify(title_mention).state == AgentState.IDLE


def test_antigravity_working_rule_matches_wrapped_narrow_footer() -> None:
    agy = load_runtimes(None)["antigravity"]
    rule = "─" * 40
    wrapped = (
        "> explain the architecture\n\n"
        "  Streaming response...\n"
        f"{rule}\n"
        "> \n"
        f"{rule}\n"
        "esc to cancel\n"
        "auto · Gemini Neon · high\n"
    )
    cls = agy.classify(wrapped)
    assert (cls.state, cls.rule) == (AgentState.BUSY, "working")
