"""No runtime pattern may stall the daemon: each reads whatever an agent's screen shows, and a match that backtracks
exponentially holds the interpreter (no thread runs, no timeout fires). So they run in a process of their own."""

import re
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from muxtower.runtimes.spec import load_runtimes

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


def patterns_in(value: Any, name: str) -> Iterator[tuple[str, re.Pattern[str]]]:
    """Every compiled pattern a runtime holds, wherever it keeps it: a new one is covered without being listed."""
    if isinstance(value, re.Pattern):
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
            print(f"{name}: {pattern.pattern}", flush=True)  # the last one printed is the one that never ended
            for screen in screens:
                started = time.perf_counter()
                pattern.search(screen)
                took = time.perf_counter() - started
                if took > LIMIT_S:
                    sys.exit(f"SLOW {took:.2f} s: {name}: {pattern.pattern}")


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
