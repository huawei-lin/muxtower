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
from muxtower.sessions.images import shown_media

# `re` given a pattern that is not written out there, and why that is fine.
ALLOWED = {
    "matching.py",  # the bounded matcher itself
    "asr/dictionary.py",  # the owner's words, escaped
}


def bare_matches(source: str) -> list[int]:
    """Lines that hand `re` (or `regex`) a pattern that is not written out there: one from a file or a request."""
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id in ("re", "regex")
        and node.func.attr != "escape"
        and not (node.args and isinstance(node.args[0], ast.Constant | ast.JoinedStr))
    ]


def test_a_pattern_someone_wrote_is_matched_by_the_bounded_matcher_only() -> None:
    assert bare_matches("import re\nre.compile(config.prompt)\nre.search(p, text)\nre.compile('^x')") == [2, 3]
    package = Path(muxtower.__file__).parent
    files = {str(p.relative_to(package)): p for p in package.rglob("*.py") if "vendor" not in p.parts}
    found = {name: bare_matches(p.read_text()) for name, p in files.items() if name not in ALLOWED}
    assert not {name: lines for name, lines in found.items() if lines}, "use BoundedPattern (matching.py)"


def codex_tool(text: str) -> Any:
    return tool_of({"type": "custom_tool_call", "name": "exec", "input": text})


def media(text: str) -> Any:
    return shown_media("prompt", None, text)


def timed(read: Callable[[str], Any], text: str) -> None:
    """Its own CPU time, so a busy machine or a slow start counts for nothing."""
    started = time.process_time()
    read(text)
    sys.exit(time.process_time() - started > 0.6)


@pytest.mark.parametrize(
    ("read", "seed"),
    [
        (_typed, "<command-name>"), (_typed, "<command-name>x</command-name><command-args>"),
        (_typed, "<pasted_content "), (media, "!["), (media, "![a]("), (media, "![a](a.png \""),
        (codex_tool, "tools.a({"),
    ],
)  # fmt: skip
def test_reading_a_message_made_to_be_slow_is_quick(read: Callable[[str], Any], seed: str) -> None:
    """64 KB of it took up to 8 s and more, the interpreter held throughout. In a process of its own, to be ended."""
    text = (seed * (64_000 // len(seed) + 1))[:64_000]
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
    assert _typed('<pasted_content id="1">\nhello\n</pasted_content id="1">') == "hello"
    assert media("see ![a chart](out/a.png) and ![](<b.png>)") == ["out/a.png", "b.png"]
    assert codex_tool('tools.exec_command({"cmd": "ls"})')[0] == "exec_command"
