"""An owner's runtime file naming a shipped runtime overlays it (`runtimes/overlay.py`): merged by each field's kind,
checked entry by entry, a bad entry dropped and the shipped one kept, `replace` to opt out."""

import logging
from importlib import resources
from pathlib import Path

import pytest
from pydantic import BaseModel, Field

from muxtower.runtimes.kinds import ATOMIC, MERGE_KEYED, MERGE_SET, MERGE_TABLE, fields_without_kind
from muxtower.runtimes.migration import as_before
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Runtime, RuntimeConfig, load_runtimes
from tests import screens

DEFAULTS = resources.files("muxtower.runtimes") / "defaults"
SHIPPED = load_runtimes(None)


def shipped_text(name: str) -> str:
    return (DEFAULTS / f"{name}.toml").read_text()


def load(tmp_path: Path, name: str, text: str, caplog: pytest.LogCaptureFixture | None = None) -> Runtime:
    (tmp_path / f"{name}.toml").write_text(text)
    if caplog is None:
        return load_runtimes(tmp_path)[name]
    with caplog.at_level(logging.INFO, "muxtower.runtimes"):
        return load_runtimes(tmp_path)[name]


def rule_names(runtime: Runtime) -> list[str]:
    return [r.name for r in runtime.config.rules]


def logged(caplog: pytest.LogCaptureFixture, level: int = logging.WARNING) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == level]


# --- kinds ----------------------------------------------------------------------------------------------------


def test_every_list_table_and_model_of_a_runtime_says_how_it_merges() -> None:
    assert fields_without_kind(RuntimeConfig) == []


def test_the_kinds_walk_catches_a_field_without_a_kind_or_with_one_that_does_not_fit() -> None:
    from typing import Annotated

    class Inner(BaseModel):
        names: list[str] = Field(default_factory=list)  # no kind, one level down

    class Entry(BaseModel):
        id: str

    class Bad(BaseModel):
        plain: list[str] | None = None
        table: dict[str, str] = Field(default_factory=dict)
        nested: Annotated[Inner | None, MERGE_TABLE] = None
        loose: Inner | None = None
        wrong_set: Annotated[str, MERGE_SET] = ""
        wrong_key: Annotated[list[Entry], MERGE_KEYED("name")] = Field(default_factory=list)
        set_of_tables: Annotated[list[Entry], MERGE_SET] = Field(default_factory=list)
        table_on_list: Annotated[list[str], MERGE_TABLE] = Field(default_factory=list)
        fine: Annotated[list[Entry], ATOMIC] = Field(default_factory=list)

    problems = {p.split(":")[0] for p in fields_without_kind(Bad)}
    assert problems == {
        "Bad.plain", "Bad.table", "Bad.loose", "Inner.names", "Bad.wrong_set", "Bad.wrong_key",
        "Bad.set_of_tables", "Bad.table_on_list",
    }  # fmt: skip


# --- each kind ------------------------------------------------------------------------------------------------


def test_a_two_line_file_changes_one_thing_and_keeps_the_rest_of_the_shipped_runtime(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    runtime = load(tmp_path, "claude-code", 'name = "claude-code"\nprompt_last_lines = 9\n', caplog)
    shipped = SHIPPED["claude-code"].config
    assert runtime.config == shipped.model_copy(update={"prompt_last_lines": 9})
    assert runtime.source == "builtin:claude-code.toml+user:claude-code.toml"
    assert runtime.icon == SHIPPED["claude-code"].icon
    assert "claude-code.toml overlays the shipped claude-code: fields prompt_last_lines" in caplog.text
    assert "differs from replace" not in caplog.text  # written as an overlay: nothing to migrate
    assert runtime.classify(screens.TRUST).rule == "workspace-trust"  # the rules stay (the trust-dialog failure)


def test_an_atomic_list_is_replaced_whole(tmp_path: Path) -> None:
    runtime = load(tmp_path, "claude-code", 'name = "claude-code"\nname_options = ["--title"]\nresume = ["-r"]\n')
    assert runtime.config.name_options == ["--title"] and runtime.config.resume == ["-r"]


def test_a_table_merges_key_by_key(tmp_path: Path) -> None:
    runtime = load(tmp_path, "codex", 'name = "codex"\n[menu]\nsearch_last_lines = 12\n')
    assert runtime.config.menu.search_last_lines == 12
    assert runtime.config.menu.cursor == "›" and runtime.config.menu.other_cursors == [">"]  # shipped


def test_a_set_is_the_union_shipped_entries_first(tmp_path: Path) -> None:
    runtime = load(tmp_path, "codex", 'name = "codex"\n[menu]\nnot_choices = ["^zzz", \'^[⌕🔍]\']\n')
    assert runtime.config.menu.not_choices == [*SHIPPED["codex"].config.menu.not_choices, "^zzz"]


def test_a_rule_named_as_a_shipped_one_merges_into_it(tmp_path: Path) -> None:
    runtime = load(tmp_path, "codex", 'name = "codex"\n[[rules]]\nname = "working"\npattern = "busy now"\n')
    working = next(r for r in runtime.config.rules if r.name == "working")
    shipped = next(r for r in SHIPPED["codex"].config.rules if r.name == "working")
    assert working == shipped.model_copy(update={"pattern": "busy now"})  # last_item, state: shipped
    assert rule_names(runtime) == rule_names(SHIPPED["codex"]) and runtime.origins["working"] == "shipped+user"
    assert runtime.classify("• x\n\n• busy now\n\n› hi\n").rule == "working"


def test_a_count_of_lines_kept_for_a_rule_that_counts_none_any_more_does_nothing(tmp_path: Path) -> None:
    runtime = load(tmp_path, "codex", 'name = "codex"\n[[rules]]\nname = "working"\nlast_lines = 60\n')
    working = next(r for r in runtime.config.rules if r.name == "working")
    assert working == next(r for r in SHIPPED["codex"].config.rules if r.name == "working")


def test_one_field_of_a_layout_is_changed_alone(tmp_path: Path) -> None:
    runtime = load(tmp_path, "codex", "name = \"codex\"\n[layout]\nbottom = '[›»!>]'\ncomposer = '>'\n")
    shipped = SHIPPED["codex"].config.layout
    assert shipped and runtime.config.layout == shipped.model_copy(update={"bottom": "[›»!>]", "composer": ">"})
    assert runtime.classify("• x\n\n> hi\n").box_shown


def test_a_new_rule_is_added_and_a_disabled_one_dropped(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    runtime = load(
        tmp_path,
        "codex",
        'name = "codex"\n[[rules]]\nname = "mine"\nstate = "needs_answer"\npattern = "Pick one"\n'
        '[[rules]]\nname = "rate-limit-model"\ndisabled = true\n[[rules]]\nname = "nope"\ndisabled = true\n',
        caplog,
    )
    names = rule_names(runtime)
    assert "rate-limit-model" not in names and names.index("mine") == names.index("workspace-trust") + 1
    assert runtime.origins["mine"] == "user" and runtime.origins["working"] == "shipped"
    assert "ignoring disabled rules nope in runtime file codex.toml: no shipped entry has that name" in caplog.text
    assert "added mine (user, after workspace-trust), disabled rate-limit-model" in caplog.text


def test_approve_prefer_merges_per_state_and_each_states_list_is_atomic(tmp_path: Path) -> None:
    runtime = load(tmp_path, "codex", "name = \"codex\"\n[approve.prefer]\nneeds_permission = ['^No\\b']\n")
    prefer = runtime.config.approve.prefer
    assert prefer[AgentState.NEEDS_PERMISSION] == [r"^No\b"]
    assert prefer[AgentState.PLAN_REVIEW] == SHIPPED["codex"].config.approve.prefer[AgentState.PLAN_REVIEW]


def test_lists_tried_in_order_are_replaced_whole(tmp_path: Path) -> None:
    text = 'name = "codex"\n[context]\ndetail = [\'(Why:.*)\']\n[menu]\nother_cursors = ["»"]\n'
    runtime = load(tmp_path, "codex", text)
    assert runtime.config.context.detail == ["(Why:.*)"] and runtime.config.menu.other_cursors == ["»"]


def test_permission_modes_and_usage_models_merge_by_their_keys(tmp_path: Path) -> None:
    text = (
        'name = "opencode"\n[[usage.models]]\nmatch = "acme/model-1"\ncontext_window = 64000\n'
        '[[permission_modes]]\nid = "ask"\nlabel = "Ask"\nargs = ["--ask"]\n'
    )
    runtime = load(tmp_path, "opencode", text)
    usage = runtime.config.usage
    assert usage is not None and usage.models[-1].match == "acme/model-1"
    assert usage.models[:-1] == SHIPPED["opencode"].config.usage.models  # type: ignore[union-attr]
    assert [m.id for m in runtime.config.permission_modes] == ["ask"]


def test_a_current_copy_that_reorders_its_permission_modes_keeps_its_order(tmp_path: Path) -> None:
    text = shipped_text("codex")
    first = text.index("[[permission_modes]]")
    blocks = text[first : text.index("[submit]")].split("[[permission_modes]]")[1:]
    swapped = "".join("[[permission_modes]]" + b for b in [blocks[1], blocks[0], *blocks[2:]])
    runtime = load(tmp_path, "codex", text[:first] + swapped + text[text.index("[submit]") :])
    assert [m.id for m in runtime.config.permission_modes] == ["on-request", "untrusted", "full-auto", "full-access"]


# --- guard rules (M1) -----------------------------------------------------------------------------------------


BROAD = '[[rules]]\nname = "my-proceed"\nstate = "needs_permission"\npattern = "(?i)proceed|trust|yes"\n'


def test_a_broad_new_rule_leaves_every_trust_dialog_to_its_guard_rule(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    runtime = load(tmp_path, "claude-code", 'name = "claude-code"\n' + BROAD, caplog)
    shipped = SHIPPED["claude-code"]
    samples = [v for n, v in vars(screens).items() if n.isupper() and isinstance(v, str)]
    trust = [s for s in samples if shipped.classify(s).state == AgentState.NEEDS_TRUST]
    assert len(trust) >= 3
    for screen in trust:
        assert runtime.classify(screen) == shipped.classify(screen)
    assert not [m for m in logged(caplog) if "guard rule" in m]


def test_a_rule_anchored_above_a_guard_goes_there_and_is_warned_about(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    runtime = load(tmp_path, "claude-code", 'name = "claude-code"\n' + BROAD + 'before = "mcp-server-trust"\n', caplog)
    names = rule_names(runtime)
    assert names.index("my-proceed") + 1 == names.index("mcp-server-trust")
    assert runtime.classify(screens.BYPASS_CONFIRM).rule == "my-proceed"  # the owner's choice, told
    assert (
        "claude-code.toml: rule my-proceed is above guard rule mcp-server-trust and can answer its dialog first"
        in logged(caplog)
    )


def test_changing_or_disabling_a_guard_rule_is_warned_about(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    text = (
        'name = "claude-code"\n[[rules]]\nname = "workspace-trust"\nlast_lines = 30\n'
        '[[rules]]\nname = "bypass-mode-confirm"\ndisabled = true\n'
    )
    load(tmp_path, "claude-code", text, caplog)
    warnings = logged(caplog)
    assert any("changes guard rule workspace-trust" in m for m in warnings)
    assert any("disables guard rule bypass-mode-confirm" in m for m in warnings)


def test_a_rule_next_to_a_shipped_one_above_the_guards_still_goes_below_them(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    text = 'name = "claude-code"\n[[rules]]\nname = "question"\nlast_lines = 30\n' + BROAD
    runtime = load(tmp_path, "claude-code", text, caplog)
    names = rule_names(runtime)
    assert names.index("my-proceed") == names.index("workspace-trust") + 1
    assert "runtime file claude-code.toml: rule my-proceed: placed after the guard rules, not next to question" in (
        logged(caplog, logging.INFO)
    )
    assert not [m for m in logged(caplog) if "guard rule" in m]


# --- replace --------------------------------------------------------------------------------------------------


def test_replace_true_reads_the_file_as_before(tmp_path: Path) -> None:
    text = 'replace = true\nname = "codex"\nbinary = "codex"\n[[rules]]\nname = "x"\nstate = "busy"\npattern = "X"\n'
    runtime = load(tmp_path, "codex", text)
    before = as_before(SHIPPED["codex"], {"name": "codex", "binary": "codex", "rules": [
        {"name": "x", "state": "busy", "pattern": "X"}]}, tmp_path, "codex.toml")  # fmt: skip
    assert isinstance(before, Runtime) and runtime.config == before.config
    assert rule_names(runtime) == ["x"] and runtime.source == "user:codex.toml"


def test_replace_rules_keeps_only_the_files_rules_and_merges_the_rest(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    text = (
        'replace = ["rules", "nope", "rules.working.pattern"]\nname = "codex"\n[menu]\nsearch_last_lines = 9\n'
        '[[rules]]\nname = "x"\nstate = "busy"\npattern = "X"\nafter = "working"\n'
        '[[rules]]\nname = "working"\nstate = "busy"\npattern = "W"\n'
    )
    runtime = load(tmp_path, "codex", text, caplog)
    assert rule_names(runtime) == ["x", "working"] and runtime.origins == {"x": "user", "working": "user"}
    assert runtime.config.menu.search_last_lines == 9 and runtime.config.menu.cursor == "›"
    errors = logged(caplog, logging.ERROR)
    assert "ignoring replace path 'nope' in runtime file codex.toml: no such field" in errors
    assert any("'rules.working.pattern'" in m and "below one entry" in m for m in errors)
    assert any(
        m.startswith("ignoring after in rules x of runtime file codex.toml: replace names rules") for m in errors
    )


def test_a_replaced_path_the_file_does_not_give_is_empty(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    runtime = load(
        tmp_path, "codex", 'replace = ["menu.other_cursors", "auto_approve_states"]\nname = "codex"\n', caplog
    )
    assert runtime.config.menu.other_cursors == [] and runtime.config.auto_approve_states == []
    assert "runtime file codex.toml: replace names menu.other_cursors but the file gives none: it is empty" in (
        caplog.text
    )


def test_a_replace_that_is_neither_true_nor_paths_is_ignored(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    runtime = load(tmp_path, "codex", 'replace = "rules"\nname = "codex"\nprompt_last_lines = 5\n', caplog)
    assert runtime.config.rules == SHIPPED["codex"].config.rules and runtime.config.prompt_last_lines == 5
    assert "ignoring replace in runtime file codex.toml: true, or a list of paths; the file overlays" in caplog.text


def test_replace_in_a_new_runtime_means_nothing_and_is_told(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    runtime = load(tmp_path, "aider", 'replace = true\nname = "aider"\nbinary = "aider"\n', caplog)
    assert runtime.name == "aider"
    assert "ignoring replace in runtime file aider.toml: it names no shipped runtime" in caplog.text


def test_of_two_files_naming_one_runtime_the_last_is_used_and_the_other_refused(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "codex.old.toml").write_text('name = "codex"\nprompt_last_lines = 7\n')
    runtime = load(tmp_path, "codex", 'name = "codex"\nprompt_last_lines = 8\n', caplog)
    assert runtime.config.prompt_last_lines == 8
    assert "ignoring runtime file codex.old.toml: codex.toml also names codex" in caplog.text  # D9


# --- validation -----------------------------------------------------------------------------------------------


def test_a_bad_override_keeps_the_shipped_rule(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    runtime = load(tmp_path, "codex", 'name = "codex"\n[[rules]]\nname = "working"\npattern = "("\n', caplog)
    assert runtime.config.rules == SHIPPED["codex"].config.rules
    assert "ignoring rules working in runtime file codex.toml: it does not pass its checks" in caplog.text


def test_a_bad_merged_server_keeps_the_shipped_one(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    runtime = load(tmp_path, "opencode", 'name = "opencode"\n[server]\nargs = ["--hostname", "0.0.0.0"]\n', caplog)
    assert runtime.config.server == SHIPPED["opencode"].config.server
    assert "ignoring [server] in runtime file opencode.toml" in caplog.text


def test_a_value_of_the_wrong_type_drops_only_that_value(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    runtime = load(tmp_path, "codex", 'name = "codex"\nenter_delay = "x"\nprompt_last_lines = 6\n', caplog)
    assert runtime.config.enter_delay == SHIPPED["codex"].config.enter_delay and runtime.config.prompt_last_lines == 6
    assert "ignoring enter_delay in runtime file codex.toml" in caplog.text


def test_a_pattern_that_does_not_compile_drops_only_that_value(tmp_path: Path) -> None:
    runtime = load(tmp_path, "codex", "name = \"codex\"\nprompt_last_lines = 6\n[context]\ntop = '('\n")
    assert runtime.config.context.top == SHIPPED["codex"].config.context.top and runtime.config.prompt_last_lines == 6


def test_a_table_where_a_list_belongs_keeps_the_shipped_value(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    runtime = load(tmp_path, "codex", 'name = "codex"\nmenu = "x"\n[[rules]]\nname = "x"\n', caplog)
    assert runtime.config.menu == SHIPPED["codex"].config.menu
    assert "ignoring menu in runtime file codex.toml: a table; the shipped one is kept" in caplog.text
    assert "ignoring rules x in runtime file codex.toml: it does not pass its checks" in caplog.text


def test_a_file_that_is_not_toml_leaves_the_shipped_runtime(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    runtime = load(tmp_path, "codex", 'name = "codex"\n[[rules\n', caplog)
    assert runtime.config == SHIPPED["codex"].config and runtime.source == "builtin:codex.toml"
    assert "ignoring runtime file codex.toml" in caplog.text


def test_the_marks_folder_still_wins_over_an_overlays_icon(tmp_path: Path) -> None:
    mark = (Path(__file__).parent / "fixtures" / "mark.svg").read_bytes()
    owner, marks = tmp_path / "runtimes", tmp_path / "marks"
    owner.mkdir()
    marks.mkdir()
    (owner / "codex.toml").write_text('name = "codex"\nicon = "own.svg"\n')
    (owner / "own.svg").write_bytes(mark.replace(b"M12 2", b"M11 2"))
    (marks / "codex.svg").write_bytes(mark)
    runtime = load_runtimes(owner)["codex"]
    assert runtime.icon is not None and runtime.icon.svg != mark and runtime.config.icon == "own.svg"
    runtime = load_runtimes(owner, marks)["codex"]
    assert runtime.icon is not None and runtime.icon.svg == mark


def test_an_overlay_changing_one_rule_reads_every_other_sample_as_shipped(tmp_path: Path) -> None:
    runtime = load(tmp_path, "claude-code", 'name = "claude-code"\n[[rules]]\nname = "working"\npattern = "\\\\AZZZ"\n')
    shipped = SHIPPED["claude-code"]
    samples = [v for n, v in vars(screens).items() if n.isupper() and isinstance(v, str)]
    assert len(samples) > 50
    for screen in samples:
        if shipped.classify(screen).rule != "working":
            assert runtime.classify(screen) == shipped.classify(screen)


def test_a_replaced_key_of_a_table_the_runtime_lacks_leaves_it_off(tmp_path: Path) -> None:
    runtime = load(tmp_path, "codex", 'replace = ["suggestion.style", "submit.placeholder"]\nname = "codex"\n')
    assert runtime.config.suggestion is None  # nothing made where nothing was
    assert runtime.config.submit is not None and runtime.config.submit.placeholder is None


def test_a_shipped_rule_the_file_moves_above_a_guard_is_warned_about(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    text = 'name = "claude-code"\n[[rules]]\nname = "dialog-menu"\nbefore = "workspace-trust"\n'
    runtime = load(tmp_path, "claude-code", text, caplog)
    names = rule_names(runtime)
    assert names.index("dialog-menu") + 1 == names.index("workspace-trust")
    assert "claude-code.toml: rule dialog-menu is above guard rule workspace-trust and can answer its dialog first" in (
        logged(caplog)
    )
    # Shipped above a guard, left there: nothing to warn about (a verbatim copy logs no guard warning either).
    caplog.clear()
    load(tmp_path, "claude-code", 'name = "claude-code"\n[[rules]]\nname = "question"\nlast_lines = 30\n', caplog)
    assert not [m for m in logged(caplog) if "guard rule" in m]


def test_a_bad_reset_format_drops_only_that_format(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    text = 'name = "antigravity"\n[[rules]]\nname = "quota-banner"\nresets_formats = ["%b %d", "%b %d at %I %p"]\n'
    runtime = load(tmp_path, "antigravity", text, caplog)
    banner = next(r for r in runtime.config.rules if r.name == "quota-banner")
    shipped = next(r for r in SHIPPED["antigravity"].config.rules if r.name == "quota-banner")
    assert banner.resets == shipped.resets and banner.resets_formats == ["%b %d at %I %p"]
    assert "ignoring a reset format of rule quota-banner: reset format '%b %d' reads no hour" in caplog.text
    assert runtime.classify(screens.AGY_QUOTA_CLOSED).rule == "quota-banner"


def test_no_usable_reset_format_drops_the_reset_and_keeps_the_rule(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    text = 'name = "antigravity"\n[[rules]]\nname = "quota-banner"\nresets_formats = ["%b %d", "%Q"]\n'
    runtime = load(tmp_path, "antigravity", text, caplog)  # load_runtimes keeps the runtime and the rule
    banner = next(r for r in runtime.config.rules if r.name == "quota-banner")
    assert banner.resets is None and banner.resets_formats == []
    assert "ignoring resets of rule quota-banner: no reset format it can use" in caplog.text
    found = runtime.classify(screens.AGY_QUOTA_CLOSED)
    assert found.rule == "quota-banner" and found.resets_at is None


def test_a_new_runtime_with_a_bad_reset_format_still_loads(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    text = (
        'name = "acme-agent"\nbinary = "acme"\n[[rules]]\nname = "limit"\nstate = "error"\npattern = "Limit"\n'
        'resets = "resets (\\\\S+)"\nresets_formats = ["%b %d", "%I%p"]\n'
    )
    runtime = load(tmp_path, "acme-agent", text, caplog)
    limit = next(r for r in runtime.config.rules if r.name == "limit")
    assert limit.resets_formats == ["%I%p"] and "ignoring a reset format of rule limit" in caplog.text


@pytest.mark.parametrize(
    "extra",
    ['resets = "resets (\\\\S+)"\n', 'resets_formats = ["%I %p"]\n'],  # one without the other
)
def test_a_new_rule_with_half_a_reset_keeps_the_rule_without_it(tmp_path: Path, extra: str) -> None:
    text = f'name = "antigravity"\n[[rules]]\nname = "mine"\nstate = "needs_answer"\npattern = "Pick"\n{extra}'
    mine = next(r for r in load(tmp_path, "antigravity", text).config.rules if r.name == "mine")
    assert mine.resets is None and mine.resets_formats == []


def test_a_new_rule_with_a_bad_place_is_ignored(tmp_path: Path) -> None:
    text = (
        'name = "antigravity"\n[[rules]]\nname = "mine"\nstate = "needs_answer"\npattern = "Pick"\n'
        "below_prompt = true\nreplaces_prompt = true\n"
    )
    assert "mine" not in rule_names(load(tmp_path, "antigravity", text))


def test_choice_lines_is_refused_where_the_menu_names_checkboxes(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert SHIPPED["claude-code"].config.menu.checkboxes  # #001's action rows: a shallower line is a choice of its own
    text = (
        'name = "claude-code"\n[[rules]]\nname = "described"\nstate = "needs_answer"\npattern = "Pick a plan"\n'
        "choice_lines = 2\n"
    )
    runtime = load(tmp_path, "claude-code", text, caplog)
    assert "described" not in rule_names(runtime)
    assert "ignoring rules described in runtime file claude-code.toml: choice_lines cannot be used" in caplog.text
    assert "remove choice_lines from the rule or checkboxes from [menu]" in caplog.text
    assert rule_names(runtime) == rule_names(SHIPPED["claude-code"])
    # Where the menu names none, as Antigravity's, the shipped rule that uses it stays.
    assert not SHIPPED["antigravity"].config.menu.checkboxes and "quota-limit" in rule_names(SHIPPED["antigravity"])


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("prompt = '^>'\n", "sets prompt, which only the dialog rules"),
        ("[submit]\nbox = '^>(.*)'\n", "sets submit.box, which only the dialog rules"),
        ("prompt = '^>'\n[layout]\nbottom = '>'\n", None),
        ("busy_stale_seconds = 5\n", None),
    ],
)
def test_a_file_from_before_layouts_is_told_what_its_box_still_counts_for(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, text: str, said: str | None
) -> None:
    caplog.set_level("INFO")
    load(tmp_path, "codex", f'name = "codex"\n{text}')
    lines = [r.getMessage() for r in caplog.records if "[layout]" in r.getMessage()]
    assert len(lines) == (1 if said else 0) and (said is None or said in lines[0])
