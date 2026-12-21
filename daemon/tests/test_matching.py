"""Text from outside never stops the daemon: a pattern someone wrote is matched through `matching.py`, and the ones
written here are linear on text made to be slow."""

import ast
import multiprocessing
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import muxtower
from muxtower.agents.codex.rollout import tool_of
from muxtower.claude_conversation import _typed
from muxtower.runtimes.ghost import GhostConfig, ghost_only
from muxtower.runtimes.spec import ANSI, left_of_preview, load_runtimes
from muxtower.sessions.files import linked_files
from muxtower.sessions.images import shown_media
from muxtower.sessions.shell_prefix import slash_command as refused_slash
from muxtower.slash.service import parse as slash_command
from muxtower.slash.syntax import command_word

# `re` given a pattern that is not written out there, and why that is fine.
ALLOWED = {
    "matching.py",  # the bounded matcher itself
    "asr/dictionary.py",  # the owner's words, escaped
}


def constants(tree: ast.Module) -> set[str]:
    """Names a module gives a value at its top level, in capitals."""
    given = [t for node in tree.body if isinstance(node, ast.Assign) for t in node.targets]
    names = [n for t in given for n in (t.elts if isinstance(t, ast.Tuple) else [t])]
    return {n.id for n in names if isinstance(n, ast.Name) and n.id.isupper()}


SIZE = 128_000  # characters: a pasted file, a pane full of links


def bare_matches(source: str) -> list[int]:
    """Lines that hand `re` (or `regex`) a pattern that is not written out there (in full, or with the module's own
    constants in it): one from a file or a request."""
    tree = ast.parse(source)
    known = constants(tree)

    def written_out(pattern: ast.expr) -> bool:
        if isinstance(pattern, ast.JoinedStr):
            parts = [p.value for p in pattern.values if isinstance(p, ast.FormattedValue)]
            return all(isinstance(p, ast.Name) and p.id in known for p in parts)
        return isinstance(pattern, ast.Constant)

    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id in ("re", "regex")
        and node.func.attr != "escape"
        and not (node.args and written_out(node.args[0]))
    ]


def test_a_pattern_someone_wrote_is_matched_by_the_bounded_matcher_only() -> None:
    planted = "EXT = 'png'\nre.compile(config.prompt)\nre.search(p, text)\nre.compile(f'{config.prompt}')\n"
    assert bare_matches(planted + "re.compile('^x')\nre.compile(f'[.]{EXT}')") == [2, 3, 4]
    package = Path(muxtower.__file__).parent
    files = {str(p.relative_to(package)): p for p in package.rglob("*.py") if "vendor" not in p.parts}
    found = {name: bare_matches(p.read_text()) for name, p in files.items() if name not in ALLOWED}
    assert not {name: lines for name, lines in found.items() if lines}, "use BoundedPattern (matching.py)"


def codex_tool(text: str) -> Any:
    return tool_of({"type": "custom_tool_call", "name": "exec", "input": text})


def media(text: str) -> Any:
    return shown_media("prompt", None, text)


def plain(text: str) -> Any:
    return ANSI.sub("", text)


def menu_lines(text: str) -> Any:
    """In a preview's frame (where it ends, its edge) and after it (where another starts)."""
    return left_of_preview(["some text  ╭──", text, "some text  ╰──", text])


def ghost(text: str) -> bool:
    """A box line read for ghost text, every style declared, the cursor not asked."""
    said = GhostConfig(colours=[90], palette=[244], rgb_grey=[96, 200], cursor_at_start=False)
    return ghost_only(said, ["> " + text], 0, 2, 0, None)


def interaction(text: str) -> Any:
    """Claude Code's interaction area: every hint, not_footer and chrome pattern straight on the text (the engine,
    no time limit), then the footer predicate on a line of it and on its lines as a screen's bottom."""
    runtime = load_runtimes(None)["claude-code"]
    for pattern in runtime.interaction_patterns:
        pattern.bounded.compiled.match(text[:2000])
        pattern.bounded.compiled.search(text[:2000])
    lines = text[:20000].splitlines() or [text[:20000]]
    return runtime.interaction.is_footer(text), runtime.interaction.footer_line(lines), runtime._live_menu(lines)


def guard(text: str) -> str | None:
    """The guard on others' text, with nothing allowed."""
    return refused_slash(text, [])


def timed(read: Callable[[str], Any], text: str) -> None:
    """Its own CPU time, so a busy machine or a slow start counts for nothing."""
    started = time.process_time()
    read(text)
    sys.exit(time.process_time() - started > 0.6)


@pytest.mark.parametrize(
    ("read", "seed"),
    [
        (_typed, "<command-name>"), (_typed, "<command-name>x</command-name><command-args>"),
        (_typed, "<pasted_content "), (_typed, "<bash-input>"), (command_word, "/a"),
        (slash_command, "/a"), (slash_command, "/a \t"), (slash_command, "/a\n"),
        (command_word, " \n"), (command_word, "\ufeff"), (guard, "\x15/a"), (guard, "/a\r\n"),
        (media, "!["), (media, "![a]("), (media, "![a](a.png \""),
        (codex_tool, "tools.a({"), (media, "a="), (media, "iVBORw0KGgo+AAAA/NSUhEUg"), (media, "=a/.png"),
        (ghost, "\x1b[2m"), (ghost, "\x1b[38;5;"), (ghost, "\x1b[2;"), (ghost, "\x1b[2ma"),
        (ghost, "\x1b[7m"), (ghost, "\x1b[7ma"), (ghost, "\x1b[38;2;99;99;99m給"), (ghost, "e\u0301"),
        (interaction, "↑/"), (interaction, "a to "), (interaction, "enter to a"), (interaction, "· "),
        (interaction, "ctrl+a to "), (interaction, " to\t"), (interaction, "esc to cancel · "),
        (interaction, "❯ 1. a\n"), (interaction, "  2. a\n     b\n"), (interaction, "─" * 8 + "\n"),
        (menu_lines, " "),  # one line: `capture-pane -J` joins wrapped rows
        (plain, "\x1b]8;;https://example.com/a"), (plain, "\x1b]8;;https://example.com/a\x1b\\link\x1b]8;;\x1b\\"),
        (linked_files, "["), (linked_files, "[a]("), (linked_files, "[a](<"), (linked_files, "[a](a.md \""),
        (linked_files, "[a](x"),
    ],
)  # fmt: skip
def test_reading_a_message_made_to_be_slow_is_quick(read: Callable[[str], Any], seed: str) -> None:
    """Half of it took up to 8 s and more, the interpreter held throughout. In a process of its own, to be ended."""
    text = (seed * (SIZE // len(seed) + 1))[:SIZE]
    run = multiprocessing.get_context("spawn").Process(target=timed, args=(read, text), daemon=True)
    run.start()
    run.join(30)
    if run.is_alive():
        run.kill()
    assert run.exitcode == 0, f"{read.__name__} is slow on {seed!r}"


def test_what_they_read_is_as_before() -> None:
    command = "<command-message>loop</command-message>\n<command-name>/loop</command-name>\n"
    assert _typed(command + "<command-args>5m check\nthe build</command-args>") == "/loop 5m check\nthe build"
    assert _typed(command) == "/loop" and _typed("<command-name> cost </command-name>") == "/cost"
    assert _typed("<bash-input>git status</bash-input>") == "!git status"
    assert _typed("<bash-stdout>x</bash-stdout>") is None
    assert _typed('<pasted_content id="1">\nhello\n</pasted_content id="1">') == "hello"
    assert media("see ![a chart](out/a.png) and ![](<b.png>)") == ["out/a.png", "b.png"]
    assert codex_tool('tools.exec_command({"cmd": "ls"})')[0] == "exec_command"
    assert media("图/srv/a.png，then ~/b/c.JPG and ../d.mp4, not https://example.com/e.png") == [
        "/srv/a.png", "~/b/c.JPG", "../d.mp4",
    ]  # fmt: skip
    linked = "\x1b[1msee \x1b]8;;https://example.com/a\x1b\\this\x1b]8;;\x1b\\\x1b[0m and \x1b]0;title\x07that"
    assert plain(linked) == "see this and that"
