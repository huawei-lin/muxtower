"""The model and effort read off each agent's screen (`runtimes/model_shown.py`) and off what Claude Code's /model and
/effort answer, so a change made in the terminal shows before the next response. Screens captured from Claude Code
2.1.356, Codex 0.179.0, Antigravity 1.6.3 and OpenCode 1.18.30."""

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.infra.bus import EventBus
from muxtower.infra.db import Database
from muxtower.runtimes.models import ModelInfo
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.models import CreateSession, ReconfigureSession
from muxtower.tokens.in_use import in_use, listed_model
from muxtower.tokens.models import ModelInUse
from muxtower.tokens.readers import ClaudeTranscriptReader, InUse
from muxtower.tokens.service import TokenUsage
from muxtower.tokens.store import TokenStore
from tests.fakes import FakeTmux
from tests.test_model_in_use import claude
from tests.test_tokens import watch, write

RULE, NARROW = "─" * 100, "─" * 46
T1, T2 = "2026-12-10T10:00:00Z", "2026-12-10T10:05:00Z"


def claude_screen(above: str, rule: str = RULE, typed: str = "") -> str:
    return f"{above}\n{rule}\n❯ {typed}\n{rule}\n  ⏸ manual mode on · ? for shortcuts\n"


def codex_screen(status: str, rule: str = RULE) -> str:
    box = f"{rule}\n› Ask Codex to do anything\n{rule}"
    return f"• Model changed to gpt-6.2-sol medium\n\n{box}\n  {status}\n  ? for shortcuts\n"


def agy_screen(footer: str, rule: str = RULE) -> str:
    return f"  Gemini Neon (High)\n  ~/projects/web\n\n{rule}\n>\n{rule}\n{footer}\n"


def opencode_screen(line: str, after: str = "") -> str:
    return f"  ┃\n  ┃  Ask anything…\n  ┃\n  ┃  {line}\n{after}  ╹{'▀' * 40}\n      tab agents  ctrl+p commands\n"


SHORTCUT = "∷ Model set to opus (claude-opus-5-6) for this session only"
HINT = " " * 80 + "● high · /effort"


@pytest.mark.parametrize(
    ("runtime", "screen", "expected"),
    [
        ("claude-code", claude_screen(f"● Done.\n\n{SHORTCUT}\n{HINT}"), ("claude-opus-5-6", "high")),
        ("claude-code", claude_screen(SHORTCUT), ("claude-opus-5-6", None)),
        (
            "claude-code",
            claude_screen("∷ Model set to opus (claude-opus-5-6)\n  for this session only", NARROW),
            ("claude-opus-5-6", None),
        ),
        (
            "claude-code",
            claude_screen(HINT.replace("● high", "◈ max"), typed="模型“草稿”"),
            (None, "max"),
        ),
        # A fresh screen: its text at the top, the box at the bottom.
        ("claude-code", claude_screen(f"Claude Code v2\n{SHORTCUT}" + "\n" * 25 + HINT), ("claude-opus-5-6", "high")),
        # A turn since: its log knows better. A draft, a reply or a prompt with the words is no notice.
        ("claude-code", claude_screen(f"{SHORTCUT}\n\n❯ hi\n\n● Hello"), (None, None)),
        ("claude-code", claude_screen(f"● It says:\n  {SHORTCUT}"), (None, None)),
        ("claude-code", claude_screen("● Done.", typed=SHORTCUT), (None, None)),
        ("codex", codex_screen("GPT-6.2-Sol medium · ~/projects/web"), ("GPT-6.2-Sol", "medium")),
        ("codex", codex_screen("GPT-6.1 Terra xhigh fast · ~/w"), ("GPT-6.1 Terra", "xhigh")),
        ("codex", codex_screen("gpt-5.5-codex default · /tmp/claude/\n  s/work", NARROW), ("gpt-5.5-codex", None)),
        ("codex", codex_screen("~/projects/web · main"), (None, None)),  # arranged by its owner
        ("antigravity", agy_screen("? for shortcuts      plan · Gemini Carbon · medium"), ("Gemini Carbon", "medium")),
        ("antigravity", agy_screen("? for shortcuts    Gemini Neon · high", NARROW), ("Gemini Neon", "high")),
        ("antigravity", agy_screen("esc to cancel      Claude Opus 5.5 · low"), ("Claude Opus 5.5", "low")),
        ("antigravity", agy_screen("? for shortcuts   Gemini · low · 1 task(s) · /tasks"), ("Gemini", "low")),
        ("antigravity", agy_screen("  plan · Orchestrator · Gemini Neon · high"), ("Orchestrator", "")),
        ("antigravity", agy_screen("? for shortcuts    plan · Gemini Car…", NARROW), (None, None)),
        ("opencode", opencode_screen("Build · Claude Sonnet 5 Anthropic"), ("Claude Sonnet 5 Anthropic", "")),
        ("opencode", opencode_screen("Build · GPT-5.6 Terra Pro OpenAI · low"), ("GPT-5.6 Terra Pro OpenAI", "low")),
        (
            "opencode",
            opencode_screen("Build ·GPT-5.6 Terra Pro OpenAI· low", "  ┃\n"),
            ("GPT-5.6 Terra Pro OpenAI", "low"),
        ),
    ],
)
def test_what_each_agents_screen_shows(runtime: str, screen: str, expected: tuple[str | None, str | None]) -> None:
    shown = load_runtimes(None)[runtime].model_shown_of(screen)
    assert shown is not None and (shown.model, shown.effort) == expected


@pytest.mark.parametrize("runtime", ["claude-code", "codex", "antigravity", "opencode"])
@pytest.mark.parametrize("screen", ["", "\n\n", "$ ls\nREADME.md\n$ ", f"{SHORTCUT}\n{HINT}"])
def test_no_input_box_shows_nothing(runtime: str, screen: str) -> None:
    assert load_runtimes(None)[runtime].model_shown_of(screen) is None


LISTED = (("Gemini Carbon (High)", "gemini-4-carbon-high"), ("Gemini Carbon (Low)", "gemini-4-carbon-low"),
          ("GPT-6.2-Sol", "gpt-6.2-sol"), ("x", "anthropic/claude-sonnet-5"))  # fmt: skip


@pytest.mark.parametrize(
    ("name", "effort", "ids", "expected"),
    [
        ("Opus 5.6", None, ("claude-sonnet-5-6", "claude-opus-5-6"), "claude-opus-5-6"),
        ("Haiku 4.5", None, ("claude-haiku-4-5-20251001",), "claude-haiku-4-5-20251001"),
        ("Opus 5.6", None, ("claude-opus-5-6[1m]",), "claude-opus-5-6"),
        ("Gemini Carbon", "low", (), "gemini-4-carbon-low"),
        ("GPT-6.2-Sol", "medium", (), "gpt-6.2-sol"),
        ("Orchestrator", "", ("gemini-pro-orchestrator",), "gemini-pro-orchestrator"),
        ("Claude Sonnet 5 Anthropic", "", (), "anthropic/claude-sonnet-5"),
        ("Opus 5", None, ("claude-opus-5-6", "claude-opus-4-5"), "Opus 5"),  # not one of another version
        ("模型", None, ("claude-opus-5-6",), "模型"),
        ("…", None, ("claude-opus-5-6",), "…"),
    ],
)
def test_the_model_a_screen_names(name: str, effort: str | None, ids: tuple[str, ...], expected: str) -> None:
    assert listed_model(name, effort, ids, LISTED) == expected


# --- what Claude Code's commands answer, in its log ---------------------------------------------------------------


def answered(text: str, at: str = T2, **extra: object) -> str:
    content = f"<local-command-stdout>{text}</local-command-stdout>"
    return json.dumps({"type": "user", "timestamp": at, "message": {"role": "user", "content": content}, **extra},
                      ensure_ascii=False)  # fmt: skip


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Set model to `Opus 5.6` and saved as your default for new sessions", ("Opus 5.6", None)),
        ("Set model to `Opus 5.6 (default)` and saved as your default for new sessions", ("Opus 5.6", None)),
        (
            "Set model to `Fable 5.2` and saved as your default for new sessions with `xhigh` effort",
            ("Fable 5.2", "xhigh"),
        ),
        ("Set model to \x1b[1mOpus 5.6\x1b[22m", ("Opus 5.6", None)),
        ("Set effort level to max (this session only): Maximum capability", ("claude-sonnet-5-6", "max")),
        ("Effort level set to auto", ("claude-sonnet-5-6", None)),
        ("Kept model as `Opus 5.6`", ("claude-sonnet-5-6", "high")),
        ("Cancelled", ("claude-sonnet-5-6", "high")),
        ("Set model to “Opus”", ("claude-sonnet-5-6", "high")),
    ],
)
def test_what_model_and_effort_answer(text: str, expected: tuple[str, str | None]) -> None:
    reader = ClaudeTranscriptReader()
    reader.feed(claude("a", T1, "claude-sonnet-5-6", "high").encode())
    assert reader.feed(answered(text, isSidechain=True).encode()) is None
    assert reader.feed(answered(text).encode()) is None  # no usage
    used = reader.in_use()
    assert used and (used.model, used.effort) == expected
    assert (reading := reader.reading()) and reading.model == "claude-sonnet-5-6"  # the context's, until a response


# --- against the log and the launch options -----------------------------------------------------------------------

NOW = datetime(2026, 12, 10, 10, tzinfo=UTC)
EARLIER, LATER = NOW - timedelta(minutes=1), NOW + timedelta(minutes=1)
SEEN = InUse("claude-sonnet-5-6", "low", NOW)


@pytest.mark.parametrize(
    ("model", "effort", "chosen_at", "expected"),
    [
        (("claude-opus-5-6", LATER), None, None, ("claude-opus-5-6", None)),  # its effort is not the last one's
        (("claude-opus-5-6", LATER), ("max", LATER), None, ("claude-opus-5-6", "max")),
        (("claude-opus-5-6", LATER), ("max", NOW), None, ("claude-opus-5-6", None)),  # the effort of the one before
        (("claude-sonnet-5-6", LATER), None, None, ("claude-sonnet-5-6", "low")),
        (("claude-sonnet-5-6", LATER), ("", LATER), None, ("claude-sonnet-5-6", None)),
        (None, ("max", LATER), None, ("claude-sonnet-5-6", "max")),
        (("claude-opus-5-6", EARLIER), ("max", EARLIER), None, ("claude-sonnet-5-6", "low")),  # a response since
        (("claude-opus-5-6", LATER), ("max", LATER), LATER + timedelta(1), ("haiku", "high")),  # started again since
    ],
)
def test_the_newest_word_counts(
    model: tuple[str, datetime] | None, effort: tuple[str, datetime] | None, chosen_at: datetime | None,
    expected: tuple[str, str | None],
) -> None:  # fmt: skip
    found = in_use(SEEN, "haiku", "high", chosen_at, False, model, effort)
    assert found == ModelInUse(model=expected[0], effort=expected[1])


def test_an_effort_chosen_before_the_log_names_a_model(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    db.migrate()
    watched = [watch(write(tmp_path / "a.jsonl", answered("Set effort level to max", T1)))]
    for _ in range(2):  # the second as after a restart
        tokens = TokenUsage(TokenStore(db), lambda: watched)
        tokens.poll()
        seen = tokens.in_use("s1")
        assert seen and (seen.model, seen.effort) == ("", "max")
        assert in_use(seen, "sonnet", "low", None, False) == ModelInUse(model="sonnet", effort="max")
        assert in_use(seen, "sonnet", "low", LATER, False) == ModelInUse(model="sonnet", effort="low")  # chosen since
        assert in_use(seen, None, None, None, False) is None
        assert in_use(seen, "sonnet", None, None, False, None, ("low", LATER)) == ModelInUse(
            model="sonnet", effort="low"
        )
    watched[0] = watch(write(tmp_path / "a.jsonl", claude("a", T1, "claude-opus-5-6", "high"), append=True))
    tokens.poll()
    watched[0] = watch(write(tmp_path / "b.jsonl", answered("Set effort level to low")))  # after a /clear
    tokens.poll()
    seen = tokens.in_use("s1")
    assert seen and (seen.model, seen.effort) == ("claude-opus-5-6", "low")


def test_an_effort_chosen_after_the_shortcut_keeps_its_model() -> None:
    seen = InUse("claude-sonnet-5-6", "max", NOW, effort_at=LATER)  # /model, the shortcut (not logged), /effort max
    shown = ("claude-fable-5-2", NOW + timedelta(seconds=30))
    assert in_use(seen, None, None, None, False, shown) == ModelInUse(model="claude-fable-5-2", effort="max")
    assert in_use(seen, None, None, None, False) == ModelInUse(model="claude-sonnet-5-6", effort="max")
    after = ("claude-fable-5-2", LATER + timedelta(1))
    assert in_use(seen, None, None, None, False, after) == ModelInUse(model="claude-fable-5-2", effort=None)


def test_a_screen_alone() -> None:
    assert in_use(None, None, None, None, False, ("gpt-6.2-sol", NOW), ("low", NOW)) == ModelInUse(
        model="gpt-6.2-sol", effort="low"
    )
    assert in_use(None, None, None, None, False, None, ("low", NOW)) is None  # an effort of no known model


# --- in the API ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("runtime", "before", "after", "expected"),
    [
        ("claude-code", claude_screen("● Done."), claude_screen(f"● Done.\n{SHORTCUT}\n{HINT}"),
         ("claude-opus-5-6", "high")),
        ("codex", codex_screen("GPT-5.5 low · ~/w"), codex_screen("GPT-6.2-Sol high · ~/w"), ("gpt-6.2-sol", "high")),
        ("antigravity", agy_screen("  Gemini Neon · low"), agy_screen("  Gemini Carbon · high"),
         ("gemini-4-carbon", "high")),
        ("opencode", opencode_screen("Build · X Y"), opencode_screen("Build · Claude Sonnet 5 Anthropic · high"),
         ("anthropic/claude-sonnet-5", "high")),
    ],
)  # fmt: skip
def test_a_change_in_the_terminal_shows_with_the_next_look(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, runtime: str, before: str,
    after: str, expected: tuple[str, str],
) -> None:  # fmt: skip
    app.state.sessions.model_catalog.lookup = lambda _: ([ModelInfo(id=i, label=n) for n, i in LISTED], True)
    created = app.state.sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path), name="t"))
    [pane] = tmux.panes.values()

    def get() -> dict[str, str | None] | None:
        said: dict[str, str | None] | None = client.get(f"/v1/sessions/{created.id}", headers=auth).json()["in_use"]
        return said

    pane.screen = before
    app.state.monitor.tick()
    app.state.token_usage.service._in_use[created.id] = InUse("model-0", "low", datetime.now(UTC))
    pane.screen = after
    app.state.monitor._captured.clear()
    assert app.state.monitor.tick().sessions_changed
    assert get() == {"model": expected[0], "effort": expected[1]}
    app.state.monitor._captured.clear()
    assert not app.state.monitor.tick().sessions_changed  # the same: no news to every device
    if runtime == "claude-code":  # its notice is over with the next response; a status line stays true
        app.state.token_usage.service._in_use[created.id] = InUse("model-9", "max", datetime.now(UTC))
        pane.screen = claude_screen(f"{SHORTCUT}\n❯ hi\n● Hello")
        app.state.monitor._captured.clear()
        app.state.monitor.tick()
        assert get() == {"model": "model-9", "effort": "max"}
    app.state.reconfigurer.reconfigure(created.id, ReconfigureSession(model="model-1", effort="low"))
    assert (said := get()) and (said["model"], said["effort"]) == ("model-1", "low")


def test_a_notice_of_a_logged_change_has_the_log_read_at_once(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="t"))
    [pane] = tmux.panes.values()
    asked: list[bool] = []
    app.state.monitor.model_logged = lambda: asked.append(True)

    def look(above: str) -> int:
        pane.screen = claude_screen(above)
        app.state.monitor._captured.clear()
        app.state.monitor.tick()
        return len(asked)

    assert look("● Done.") == 0
    opus = "❯ /model opus\n  ⎿  Set model to Opus 5.6 and saved as your default for new sessions"
    assert look(opus) == look(opus) == 1
    assert look(f"{opus}\n❯ /effort max\n  ⎿  Set effort level to max (this session\n     only): Maximum") == 2
    assert look("❯ /effort auto\n  ⎿  Effort level set to auto") == 3
    assert look("❯ /model\n  ⎿  Kept model as Opus 5.6") == 3


def test_woken_the_logs_are_read_before_the_next_round(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    db.migrate()
    log = write(tmp_path / "t.jsonl", claude("a", T1, "claude-sonnet-5-6", "high"))
    tokens = TokenUsage(TokenStore(db), lambda: [watch(log)])
    tokens.wake()  # not running yet: nothing to wake

    async def until(model: str) -> None:
        while (seen := tokens.in_use("s1")) is None or seen.model != model:
            await asyncio.sleep(0.02)

    async def run() -> None:
        loop = asyncio.create_task(tokens.run_loop(EventBus(), seconds=600))
        try:
            await asyncio.wait_for(until("claude-sonnet-5-6"), 10)
            started = time.monotonic()
            write(log, answered("Set model to `Opus 5.6` and saved as your default for new sessions"), append=True)
            await asyncio.to_thread(tokens.wake)
            await asyncio.wait_for(until("Opus 5.6"), 10)
            assert time.monotonic() - started < 5
        finally:
            loop.cancel()

    asyncio.run(run())
