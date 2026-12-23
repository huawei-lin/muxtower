"""The migration guard (`runtimes/migration.py`) as the oracle for overlays of copies already in owners' folders: a
current copy reads as before, and each stale edit is told by exactly its D code. And what confines the concierge is
the shipped file's, whatever a runtime file says."""

import logging
import re
import shutil
from collections.abc import Callable
from importlib import resources
from pathlib import Path

import pytest

from muxtower.runtimes.spec import Runtime, load_runtimes

DEFAULTS = resources.files("muxtower.runtimes") / "defaults"
SHIPPED = load_runtimes(None)


def text_of(name: str) -> str:
    return (DEFAULTS / f"{name}.toml").read_text()


def with_marks(tmp_path: Path) -> Path:
    for name in ("asterisk.svg", "hexagon.svg", "braces.svg"):
        with resources.as_file(DEFAULTS / name) as svg:
            shutil.copy(svg, tmp_path / name)
    return tmp_path


def codes_of(caplog: pytest.LogCaptureFixture, file: str) -> list[str]:
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith(f"{file}: overlay differs")]
    assert len(lines) <= 1
    return re.findall(r"\b(D\d+|other)\b", lines[0].split("replace:", 1)[1]) if lines else []


def load(tmp_path: Path, name: str, text: str, caplog: pytest.LogCaptureFixture) -> Runtime:
    (tmp_path / f"{name}.toml").write_text(text)
    with caplog.at_level(logging.INFO, "muxtower.runtimes"):
        return load_runtimes(tmp_path)[name]


@pytest.mark.parametrize("name", ["claude-code", "codex", "opencode"])
def test_a_verbatim_copy_reads_as_the_shipped_runtime_and_logs_no_difference(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, name: str
) -> None:
    runtime = load(with_marks(tmp_path), name, text_of(name), caplog)
    assert runtime.config == SHIPPED[name].config and runtime.icon == SHIPPED[name].icon
    assert codes_of(caplog, f"{name}.toml") == []
    assert f"{name}.toml overlays the shipped {name}: nothing changed" in caplog.text


def _rule_blocks(text: str) -> tuple[str, list[str], str]:
    """codex.toml's head, its [[rules]] blocks and the rest: its rules are one run up to [context]."""
    start, end = text.index("[[rules]]"), text.index("\n[context]")
    return text[:start], ["[[rules]]" + b for b in text[start:end].split("[[rules]]")[1:]], text[end:]


def _named(block: str) -> str:
    found = re.search(r'^name = "([^"]+)"', block, re.M)
    assert found
    return found.group(1)


def _drop_rule(rule: str) -> Callable[[str], str]:
    def edit(text: str) -> str:
        head, blocks, tail = _rule_blocks(text)
        return head + "".join(b for b in blocks if _named(b) != rule) + tail

    return edit


def _reorder_and_drop(text: str) -> str:
    head, blocks, tail = _rule_blocks(text)
    names = [_named(b) for b in blocks]
    i, j = names.index("question"), names.index("rate-limit-model")
    blocks[i], blocks[j] = blocks[j], blocks[i]
    return head + "".join(b for b in blocks if _named(b) != "error") + tail


def _bad_pattern(rule: str) -> Callable[[str], str]:
    def edit(text: str) -> str:
        head, blocks, tail = _rule_blocks(text)
        bad = [
            re.sub(r"^pattern = .*$", "pattern = '('", b, count=1, flags=re.M) if _named(b) == rule else b
            for b in blocks
        ]
        return head + "".join(bad) + tail

    return edit


def _sub(old: str, new: str) -> Callable[[str], str]:
    def edit(text: str) -> str:
        assert old in text
        return text.replace(old, new, 1)

    return edit


STALE = {
    "D1": _sub("prompt_last_lines = 16\n", ""),
    "D2": _drop_rule("question"),
    "D3": _sub('auto_approve_states = ["needs_permission"]', "auto_approve_states = []"),
    "D4": _sub('name = "rate-limit-model"', 'name = "rate-limit-old"'),
    "D5": _bad_pattern("error"),
    "D6": lambda text: re.sub(r"^box = .*$", "box = '(unclosed'", text, count=1, flags=re.M),
    "D7": _sub('label = "Codex"', f'label = "{"x" * 41}"'),
    "D8": _reorder_and_drop,
    "D10": _sub("enter_delay = 0.15", 'enter_delay = "x"'),
    "D11": _sub(
        'auto_approve_states = ["needs_permission"]', 'auto_approve_states = ["needs_permission", "needs_trust"]'
    ),
}


@pytest.mark.parametrize("code", list(STALE))
def test_each_stale_edit_of_a_copy_is_told_by_exactly_its_code(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, code: str
) -> None:
    runtime = load(with_marks(tmp_path), "codex", STALE[code](text_of("codex")), caplog)
    assert set(codes_of(caplog, "codex.toml")) == {code}
    assert runtime.config.rules  # the overlay still runs, whatever the copy lacks
    line = next(r.getMessage() for r in caplog.records if "overlay differs" in r.getMessage())
    assert line.endswith("add replace = true to keep the old result") == (code != "D11")


def test_a_copy_of_a_rule_renamed_since_gets_both_rules(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    runtime = load(with_marks(tmp_path), "codex", STALE["D4"](text_of("codex")), caplog)
    names = [r.name for r in runtime.config.rules]
    assert names.index("rate-limit-old") == names.index("rate-limit-model") + 1


def test_a_reordered_copy_lacking_a_rule_keeps_its_order_and_gets_the_rule_back(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    runtime = load(with_marks(tmp_path), "codex", STALE["D8"](text_of("codex")), caplog)
    names = [r.name for r in runtime.config.rules]
    assert names.index("rate-limit-model") < names.index("question") and names[-1] == "error"


def test_a_copy_without_its_mark_beside_it_keeps_the_shipped_mark(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    runtime = load(tmp_path, "codex", text_of("codex"), caplog)
    assert runtime.icon == SHIPPED["codex"].icon and codes_of(caplog, "codex.toml") == ["D7"]


def test_a_copy_that_replaces_logs_no_migration_line(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    runtime = load(tmp_path, "codex", "replace = true\n" + STALE["D2"](text_of("codex")), caplog)
    assert "question" not in [r.name for r in runtime.config.rules]  # as before
    assert codes_of(caplog, "codex.toml") == []


# --- the concierge's confinement ------------------------------------------------------------------------------


CONFINING = ("confine_args", "reserved_args", "allowed_tools", "guard")


LOOSE = (
    '[concierge]\nconfine_args = []\nreserved_args = []\nallowed_tools = ["*"]\nguard = "none"\n'
    'default_model = "opus"\n'
)
LOOSENED = {
    "overlay": 'name = "claude-code"\n' + LOOSE,
    "replace the table": 'replace = ["concierge"]\nname = "claude-code"\n' + LOOSE,
    "replace the file": "replace = true\n"
    + text_of("claude-code")
    .replace('allowed_tools = ["mcp__muxtower__*", "ToolSearch"]', 'allowed_tools = ["*"]')
    .replace('default_model = "sonnet"', 'default_model = "opus"'),
}


@pytest.mark.parametrize("case", list(LOOSENED))
def test_a_runtime_file_never_changes_what_confines_the_concierge(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, case: str
) -> None:
    concierge = load(with_marks(tmp_path), "claude-code", LOOSENED[case], caplog).config.concierge
    shipped = SHIPPED["claude-code"].config.concierge
    assert concierge is not None and shipped is not None
    assert {k: getattr(concierge, k) for k in CONFINING} == {k: getattr(shipped, k) for k in CONFINING}
    assert concierge.default_model == "opus"  # the rest of the table is the owner's to set
    assert "what confines the concierge is the shipped file's" in caplog.text


def test_replace_cannot_name_what_confines_the_concierge(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    text = 'replace = ["concierge.allowed_tools"]\nname = "claude-code"\n[concierge]\nallowed_tools = ["*"]\n'
    concierge = load(tmp_path, "claude-code", text, caplog).config.concierge
    assert concierge == SHIPPED["claude-code"].config.concierge
    assert "ignoring replace path 'concierge.allowed_tools'" in caplog.text


def test_concierge_arguments_holding_a_reserved_option_keep_the_shipped_ones(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    text = 'name = "claude-code"\n[concierge]\nmodel_args = ["--model={model}", "--mcp-config=/tmp/more.json"]\n'
    concierge = load(tmp_path, "claude-code", text, caplog).config.concierge
    assert concierge is not None and concierge.model_args == ["--model={model}"]
    assert "ignoring concierge.model_args in runtime file claude-code.toml: it holds an option" in caplog.text


def test_a_runtime_file_cannot_make_a_shipped_runtime_host_the_concierge_or_change_its_hooks(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    table = '[concierge]\nconfine_args = ["--x"]\nguard = "pre_tool_use"\nallowed_tools = ["mcp__muxtower__*"]\n'
    assert load(tmp_path, "codex", 'name = "codex"\n' + table, caplog).config.concierge is None
    assert "the shipped codex cannot host the concierge" in caplog.text
    claude = load(
        tmp_path, "claude-code", 'name = "claude-code"\nhooks = "codex"\n[concierge]\nverified = "1"\n', caplog
    )
    assert claude.config.concierge is None
    assert "ignoring [concierge] in runtime file claude-code.toml: its hooks are not the shipped ones" in caplog.text


def test_a_new_runtime_still_says_its_own_concierge(tmp_path: Path) -> None:
    text = (
        'name = "acme"\nbinary = "acme"\nhooks = "claude-code"\nprompt_args = ["{prompt}"]\n[concierge]\n'
        'confine_args = ["--only-mcp"]\nguard = "pre_tool_use"\nallowed_tools = ["mcp__muxtower__*"]\n'
    )
    (tmp_path / "acme.toml").write_text(text)
    concierge = load_runtimes(tmp_path)["acme"].config.concierge
    assert concierge is not None and concierge.confine_args == ["--only-mcp"]


def test_a_rule_key_a_copy_lacks_is_told_as_d1_with_the_rule(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    start, rest = text_of("codex").split('name = "working"\n', 1)
    text = start + 'name = "working"\n' + _sub("last_item = true\n", "")(rest)
    runtime = load(with_marks(tmp_path), "codex", text, caplog)
    assert next(r for r in runtime.config.rules if r.name == "working").last_item  # the shipped value
    assert "D1 rules.working.last_item" in caplog.text


def test_a_copy_from_when_working_and_failed_were_told_by_lines_counted_still_reads_them(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    text = """name = "codex"
[[rules]]
name = "working"
pattern = 'esc\\s+to\\s+interrupt'
last_lines = 40
[[rules]]
name = "error"
pattern = '(?m)^■ (?!Conversation interrupted)[^\\n]*\\n(?:[ \\t]*\\n)*(?:[^\\n]*\\n){0,5}[^\\n]*\\Z'
"""
    runtime = load(with_marks(tmp_path), "codex", text, caplog)
    for last, state in [("• Working (3s • esc to interrupt)", "busy"), ("■ It broke.", "error"), ("• Done.", "idle")]:
        assert runtime.classify(f"› hi\n\n{last}\n\n› draft\n\n  status").state == state
