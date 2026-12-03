"""No runtime pattern may stall the daemon: each reads whatever an agent's screen shows, and a match that backtracks
exponentially holds the interpreter (no thread runs, no timeout fires). So they run in a process of their own."""

import ast
import re
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from muxtower.runtimes import patterns
from muxtower.runtimes.patterns import ScreenPattern
from muxtower.runtimes.spec import load_runtimes
from tests import screens

WIDTH, LINES = 120, 40
LIMIT_S = 0.5  # one search of one screen; a sound pattern takes a few ms, a runaway one never ends


def adversarial_screens() -> Iterator[str]:
    """Screens full of what patterns repeat over (indents, rules, prompts, choices), never ending as they expect."""
    pad = " " * (WIDTH // 2)
    lines = [
        f"{pad}x", pad + pad, f"  ⎿  {pad}x", f"│ {pad}│", "─" * WIDTH, f"❯ {pad}x", f"❯ 1. {pad}x", f"  2. {pad}x",
        f"● {pad}x", f"\x1b[2m{pad}x", "a b " * (WIDTH // 4), " " * WIDTH, "ctrl+x " * (WIDTH // 7),
    ]  # fmt: skip
    for line in lines:
        for first in ("", "❯ do it\n", "─" * WIDTH + "\n", "╭" + "─" * WIDTH + "\n"):
            yield first + f"{line}\n" * LINES + "!"
    yield "\n".join(lines * 3)


def patterns_in(value: Any, name: str) -> Iterator[tuple[str, ScreenPattern]]:
    """Every compiled pattern a runtime holds, wherever it keeps it: a new one is covered without being listed."""
    if isinstance(value, ScreenPattern):
        yield name, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from patterns_in(item, f"{name}.{key}")
    elif isinstance(value, list | tuple):
        for i, item in enumerate(value):
            yield from patterns_in(item, f"{name}[{i}]")


def search_all() -> None:
    screens = list(adversarial_screens())
    for runtime_name, runtime in load_runtimes(None).items():
        for name, pattern in patterns_in(vars(runtime), runtime_name):
            print(f"{name}: {pattern.compiled.pattern}", flush=True)  # the last one printed is the one that never ended
            for screen in screens:
                started = time.perf_counter()
                pattern.compiled.search(screen)  # the engine itself, without the time limit
                took = time.perf_counter() - started
                if took > LIMIT_S:
                    sys.exit(f"SLOW {took:.2f} s: {name}: {pattern.compiled.pattern}")


def test_no_runtime_pattern_runs_away_on_any_screen() -> None:
    try:
        done = subprocess.run(  # noqa: S603 - this interpreter, a fixed script
            [sys.executable, "-c", "from tests.test_runtime_patterns import search_all; search_all()"],
            capture_output=True, text=True, timeout=30, cwd=Path(__file__).parents[1],
        )  # fmt: skip
    except subprocess.TimeoutExpired as stuck:
        said = stuck.stdout or b""
        last = (said.decode() if isinstance(said, bytes) else said).strip().splitlines()[-1:]
        raise AssertionError(f"a pattern never finished: {last}") from None
    assert done.returncode == 0, done.stderr[-2000:]
    assert "claude-code.queued_shown" in done.stdout  # they were found


# --- an owner's own pattern, which the tests above never see ---------------------------------------

RUNAWAY = """
name = "mine"
binary = "mine"
prompt = '^>'
[[rules]]
name = "runaway"
state = "busy"
pattern = '^(a|a)*$'
[[rules]]
name = "asks"
state = "needs_permission"
pattern = 'Allow this'
"""
STUCK = "a" * 60 + "!"


def test_an_owners_runaway_pattern_is_no_match_and_the_daemon_goes_on(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "mine.toml").write_text(RUNAWAY)
    runtime = load_runtimes(tmp_path)["mine"]
    gaps: list[float] = []
    done = threading.Event()

    def another_thread() -> None:
        last = time.perf_counter()
        while not done.wait(0.005):
            now = time.perf_counter()
            gaps.append(now - last)
            last = now

    other = threading.Thread(target=another_thread)
    other.start()
    started = time.perf_counter()
    first = runtime.classify(f"{STUCK}\nAllow this?")
    took = time.perf_counter() - started
    done.set()
    other.join()
    assert first.rule == "asks"  # the other rules still count
    assert took < 5  # bounded (0.25 s on a quiet machine); without the limit it never ends
    assert len(gaps) > 5  # the interpreter was free meanwhile

    started = time.perf_counter()
    for _ in range(100):  # the ticks after it do not pay again
        runtime.classify(f"{STUCK}\nAllow this?")
    assert time.perf_counter() - started < patterns.LIMIT_S * 10
    said = [r.getMessage() for r in caplog.records if "too long" in r.getMessage()]
    assert len(said) == 1 and "mine: rule runaway" in said[0]
    assert "Allow" not in caplog.text and "aaa" not in caplog.text  # its name, never the screen


def test_a_pattern_is_tried_again_after_its_rest_and_logged_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(patterns, "LIMIT_S", 0.02)
    pattern = ScreenPattern("x: rule y", "^(a|a)*$")
    assert pattern.search(STUCK) is None and pattern.resting
    assert pattern.search("aa") is None  # it rests: not tried
    monkeypatch.setattr(patterns, "REST_S", 0.0)
    pattern._rests_until = 0.0
    assert pattern.search("aa") is not None
    assert pattern.search(STUCK) is None
    assert caplog.text.count("too long") == 1


def test_no_dialog_is_seen_while_the_input_boxs_pattern_rests() -> None:
    """Without the box a whole screen can be a dialog: one quoted in a reply would be, and be approved."""
    runtime = load_runtimes(None)["claude-code"]
    assert runtime.prompt is not None
    runtime.prompt._rests_until = time.monotonic() + 60
    assert runtime.classify(screens.IDLE_QUOTING_DIALOG).rule is None
    assert runtime.classify(screens.PERMISSION).state != "needs_permission"


def test_a_broken_pattern_leaves_out_its_file_only(tmp_path: Path) -> None:
    (tmp_path / "bad.toml").write_text('name = "bad"\nbinary = "bad"\nprompt = "(("\n')
    runtimes = load_runtimes(tmp_path)
    assert "bad" not in runtimes and "claude-code" in runtimes


def bare_matches(source: str) -> list[int]:
    """Lines that hand `re` (or `regex`) a pattern that is not written out there: a runtime's, from its file."""
    return [
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id in ("re", "regex")
        and node.func.attr != "escape"
        and not (node.args and isinstance(node.args[0], ast.Constant))
    ]


def test_runtime_patterns_go_through_screen_pattern_only() -> None:
    assert bare_matches("import re\nre.compile(config.prompt)\nre.search(p, screen)\nre.compile('^x')") == [2, 3]
    package = Path(patterns.__file__).parent
    found = {p.name: bare_matches(p.read_text()) for p in package.rglob("*.py") if p.name != "patterns.py"}
    assert not {name: lines for name, lines in found.items() if lines}, "use ScreenPattern (runtimes/patterns.py)"

    def compiled(value: Any) -> bool:
        items = value.values() if isinstance(value, dict) else value if isinstance(value, list | tuple) else ()
        return isinstance(value, re.Pattern) or any(compiled(v) for v in items)

    assert not [n for r in load_runtimes(None).values() for n, v in vars(r).items() if compiled(v)]
