"""No runtime pattern may stall the daemon: each reads whatever an agent's screen shows, and a match that backtracks
exponentially holds the interpreter (no thread runs, no timeout fires). So they run in a process of their own."""

import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from muxtower import matching
from muxtower.matching import TIMED_OUT
from muxtower.runtimes import patterns
from muxtower.runtimes.patterns import ScreenPattern
from muxtower.runtimes.spec import RuntimeConfig, inherited_fields, load_runtimes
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
            print(
                f"{name}: {pattern.bounded.compiled.pattern}", flush=True
            )  # the last one printed is the one that never ended
            for screen in screens:
                started = time.perf_counter()
                pattern.bounded.compiled.search(screen)  # the engine itself, without the time limit
                took = time.perf_counter() - started
                if took > LIMIT_S:
                    sys.exit(f"SLOW {took:.2f} s: {name}: {pattern.bounded.compiled.pattern}")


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
    assert time.perf_counter() - started < matching.LIMIT_S * 10
    said = [r.getMessage() for r in caplog.records if "too long" in r.getMessage()]
    assert len(said) == 1 and "mine: rule runaway" in said[0]
    assert "Allow" not in caplog.text and "aaa" not in caplog.text  # its name, never the screen


def test_a_patterns_rest_grows_while_it_times_out_and_ends_with_a_search_that_finishes(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    now = 1000.0
    monkeypatch.setattr(patterns.time, "monotonic", lambda: now)
    pattern = ScreenPattern("x: rule y", "a")
    answers: list[Any] = []
    monkeypatch.setattr(pattern.bounded, "search", lambda text: answers.append(text) or TIMED_OUT)
    for rest in (1, 2, 4, 8, 16, 32, 60, 60):
        assert pattern.search("a") is TIMED_OUT
        tried = len(answers)
        now += rest - 0.5
        assert pattern.search("a") is TIMED_OUT and len(answers) == tried  # it rests: not tried
        now += 0.5
    assert caplog.text.count("too long") == 1
    with monkeypatch.context() as finishes:
        finishes.setattr(pattern.bounded, "search", lambda _: None)
        assert pattern.search("b") is None
    assert pattern.search("a") is TIMED_OUT
    now += 1
    tried = len(answers)
    assert pattern.search("a") is TIMED_OUT and len(answers) == tried + 1  # a second's rest again


def test_no_dialog_is_seen_while_it_is_not_known_whether_the_input_box_shows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without the box a whole screen can be a dialog: one quoted in a reply would be, and be approved. Decided on one
    answer: the rest that ends right after the box was asked for changes nothing."""
    runtime = load_runtimes(None)["claude-code"]
    assert runtime.prompt is not None
    real, asked = runtime.prompt.search, []

    def times_out_once(text: str) -> Any:
        asked.append(text)
        return TIMED_OUT if len(asked) == 1 else real(text)

    monkeypatch.setattr(runtime.prompt, "search", times_out_once)
    assert runtime.classify(screens.IDLE_QUOTING_DIALOG).rule is None
    assert len(asked) == 1
    assert runtime.classify(screens.PERMISSION).state == "needs_permission"  # known again: seen again


def test_a_broken_pattern_leaves_out_its_file_only(tmp_path: Path) -> None:
    (tmp_path / "bad.toml").write_text('name = "bad"\nbinary = "bad"\nprompt = "(("\n')
    runtimes = load_runtimes(tmp_path)
    assert "bad" not in runtimes and "claude-code" in runtimes


def test_an_older_override_copy_keeps_what_the_agent_is_but_its_own_screen_reading(tmp_path: Path) -> None:
    """A codex.toml copied before 0.1.260 has no hold_dialog_input: its Codex messages are not held, as
    shipped. Replacing (`replace = true`), its rules stay its own (none here), never mixed with the shipped ones."""
    (tmp_path / "codex.toml").write_text('replace = true\nname = "codex"\nbinary = "codex"\n')
    (tmp_path / "claude-code.toml").write_text(
        'replace = true\nname = "claude-code"\nbinary = "claude"\nbang_commands = false\n'
    )
    runtimes = load_runtimes(tmp_path)
    codex, claude = runtimes["codex"].config, runtimes["claude-code"].config
    assert codex.hold_dialog_input is False and codex.linked_thread and codex.login_check == "codex"
    assert codex.rules == [] and codex.prompt is None
    assert not claude.bang_commands  # what the copy says wins
    assert claude.left_backgrounds and claude.lookup_continued_transcript and claude.rename_command == "/rename"


# What an override copy gives itself, read from the screen it describes or naming it: a copy that leaves one
# out means it. Every other field a shipped file sets away from its default is marked `Shipped`.
OWN = {
    "name", "binary", "hooks", "default_state", "auto_approve_states", "rules", "prompt", "prompt_last_lines",
    "prompt_start",
    "panel_rule", "panel_lines", "menu", "context", "suggestion", "send_queued", "background_tasks", "approve", "deny",
    "model_shown", "panel", "permission_modes", "trust", "interaction",
}  # fmt: skip


def test_a_field_a_shipped_file_sets_away_from_its_default_is_inherited_or_the_copys_own() -> None:
    """The next field a shipped file sets: an older override copy lacks it, so it must say which it is."""
    inherited = set(inherited_fields())
    assert not inherited & OWN
    for name, runtime in load_runtimes(None).items():
        config = runtime.config
        for field, info in RuntimeConfig.model_fields.items():
            differs = getattr(config, field) != info.get_default(call_default_factory=True)
            assert not differs or field in inherited | OWN, f"{name}.toml sets {field}: mark it Shipped or list it"


def test_shipped_runtimes_say_what_differs_between_them() -> None:
    """What the app and the daemon once told by a runtime's name, as each shipped spec says it."""
    shipped = load_runtimes(None)
    fields = (
        "bang_commands", "left_backgrounds", "linked_thread", "lookup_continued_transcript", "hold_dialog_input",
        "rename_command",
    )  # fmt: skip
    said = {name: tuple(getattr(shipped[name].config, f) for f in fields) for name in ("claude-code", "codex")}
    assert said == {
        "claude-code": (True, True, False, True, True, "/rename"),
        "codex": (False, False, True, False, False, None),
    }
