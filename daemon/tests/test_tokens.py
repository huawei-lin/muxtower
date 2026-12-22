"""Token usage (`tokens/`) from made-up logs: each Claude Code response once however often its transcript repeats
it, and once per session across a resume's copy; Codex's running totals as steps; the context and its threshold
(the window the owner set, else the model's); the provisional rewrite rule; what a restart or /clear keeps; a bad
`[usage]` entry dropped alone."""

import json
import logging
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from muxtower.infra.db import Database
from muxtower.tokens.detail import days, is_rewrite, totals
from muxtower.tokens.models import ThresholdSource
from muxtower.tokens.readers import ClaudeTranscriptReader, CodexRolloutReader, Reading
from muxtower.tokens.service import TokenUsage, Watched, threshold_of
from muxtower.tokens.spec import CompactSetting, UsageConfig, checked_usage
from muxtower.tokens.store import Row, TokenStore

CLAUDE = UsageConfig.model_validate(
    {
        "reader": "claude-transcript",
        "context_window": 200_000,
        "compact": {
            "format": "json",
            "files": ["{home}/settings.json", "{cwd}/.claude/settings.json"],
            "key": "autoCompactWindow",
            "model_key": "modelSettings.*.autoCompactWindow",
            "min_tokens": 100_000,
        },
        "models": [
            {"match": "claude-test-1", "context_window": 1_000_000, "input": 4, "cache_read": 0.2,
             "cache_write": 5, "output": 20},
            {"match": "claude-test-2", "context_window": 1_000_000, "auto_compact": 400_000},
        ],
    }
)  # fmt: skip
CODEX = UsageConfig.model_validate({"reader": "codex-rollout"})


def assistant(mid: str, at: str, inp: int, read: int, write: int, out: int, **extra: Any) -> str:
    usage = {"input_tokens": inp, "cache_read_input_tokens": read, "cache_creation_input_tokens": write,
             "output_tokens": out}  # fmt: skip
    line = {"type": "assistant", "timestamp": at, "requestId": f"req-{mid}",
            "message": {"id": mid, "model": "claude-test-1", "role": "assistant", "usage": usage}}  # fmt: skip
    return json.dumps({**line, **extra})


def token_count(at: str, inp: int, cached: int, out: int, last_input: int, window: int = 272_000) -> str:
    total = {"input_tokens": inp, "cached_input_tokens": cached, "output_tokens": out,
             "total_tokens": inp + out}  # fmt: skip
    info = {"total_token_usage": total, "last_token_usage": {"input_tokens": last_input},
            "model_context_window": window}  # fmt: skip
    return json.dumps({"timestamp": at, "type": "event_msg", "payload": {"type": "token_count", "info": info}})


def write(path: Path, *lines: str, append: bool = False) -> Path:
    with path.open("a" if append else "w") as f:
        f.write("".join(f"{line}\n" for line in lines))
    return path


@pytest.fixture
def store(tmp_path: Path) -> TokenStore:
    db = Database(tmp_path / "state.db")
    db.migrate()
    return TokenStore(db)


def usage_of(store: TokenStore, watched: list[Watched]) -> TokenUsage:
    return TokenUsage(store, lambda: watched)


def watch(path: Path, usage: UsageConfig = CLAUDE, home: Path | None = None, sid: str = "s1") -> Watched:
    return Watched(sid, usage, str(path), path.stem, "test logs", home, None)


# --- Claude Code transcripts --------------------------------------------------------------------------------------


def test_a_response_repeated_while_it_streams_and_around_tool_uses_is_counted_once_at_its_last_numbers(
    tmp_path: Path, store: TokenStore
) -> None:
    log = write(
        tmp_path / "t1.jsonl",
        assistant("msg_a", "2026-12-10T10:00:00Z", 10, 1000, 200, 5),
        assistant("msg_a", "2026-12-10T10:00:01Z", 10, 1000, 200, 40),  # the same response, a later block
        json.dumps({"type": "user", "message": {"role": "user", "content": "tool result"}}),
        assistant("msg_b", "2026-12-10T10:01:00Z", 20, 1200, 0, 7),
        assistant("msg_side", "2026-12-10T10:02:00Z", 99, 99, 99, 99, isSidechain=True),  # a subagent's
    )
    tokens = usage_of(store, [watch(log)])
    assert tokens.poll()
    rows = store.responses("s1")
    assert [(r.input, r.cache_read, r.cache_write, r.output) for r in rows] == [(10, 1000, 200, 40), (20, 1200, 0, 7)]
    context = tokens.context("s1")
    assert context is not None and context.tokens == 20 + 1200 and not context.stale
    assert context.read_at == datetime(2026, 12, 10, 10, 1, tzinfo=UTC)
    # Its last line split over two rounds: still one response, its largest numbers.
    write(log, assistant("msg_b", "2026-12-10T10:01:02Z", 20, 1200, 0, 30), append=True)
    tokens.poll()
    assert [r.output for r in store.responses("s1")] == [40, 30]


def test_a_resumed_conversation_copied_into_a_new_log_is_not_counted_twice(tmp_path: Path, store: TokenStore) -> None:
    first = write(tmp_path / "t1.jsonl", assistant("msg_a", "2026-12-10T10:00:00Z", 10, 100, 0, 5))
    watched = [watch(first)]
    tokens = usage_of(store, watched)
    tokens.poll()
    resumed = write(
        tmp_path / "t2.jsonl",
        assistant("msg_a", "2026-12-10T10:00:00Z", 10, 100, 0, 5),  # the history, copied
        assistant("msg_c", "2026-12-11T09:00:00Z", 3, 300, 0, 9),
    )
    watched[0] = watch(resumed)
    tokens.poll()
    lifetime = totals(store.responses("s1"), CLAUDE)
    assert lifetime.responses == 2 and lifetime.output == 14
    assert totals(store.responses("s1", "t2"), CLAUDE).responses == 2  # the conversation holds both


def test_a_clear_starts_a_thread_and_the_lifetime_keeps_what_was_counted(tmp_path: Path, store: TokenStore) -> None:
    first = write(tmp_path / "t1.jsonl", assistant("msg_a", "2026-12-10T10:00:00Z", 10, 100, 0, 5))
    watched = [watch(first)]
    tokens = usage_of(store, watched)
    tokens.poll()
    cleared = write(tmp_path / "t2.jsonl", json.dumps({"type": "user", "message": {"content": "hi"}}))
    watched[0] = watch(cleared)
    assert tokens.poll()  # its card's context: unknown until the new thread's first response
    assert tokens.context("s1") is None
    write(cleared, assistant("msg_d", "2026-12-12T08:00:00Z", 1, 50, 0, 2), append=True)
    tokens.poll()
    detail = tokens.detail(watched[0], UTC, "UTC")
    assert detail.thread.responses == 1 and detail.lifetime.responses == 2
    assert detail.coverage.logs == 2 and not detail.coverage.subagents_counted
    first.unlink()  # the agent removed the old log: what was counted stays
    detail = tokens.detail(watched[0], UTC, "UTC")
    assert detail.lifetime.responses == 2 and detail.coverage.missing == 1


def test_a_restart_goes_on_from_where_reading_stopped(tmp_path: Path, store: TokenStore) -> None:
    log = write(tmp_path / "t1.jsonl", assistant("msg_a", "2026-12-10T10:00:00Z", 10, 100, 0, 5))
    usage_of(store, [watch(log)]).poll()
    write(log, assistant("msg_b", "2026-12-10T10:05:00Z", 1, 400, 0, 5), append=True)
    again = usage_of(store, [watch(log)])  # a new daemon: the same store
    again.poll()
    context = again.context("s1")
    assert context is not None and context.tokens == 401 and len(store.responses("s1")) == 2


def test_a_compaction_leaves_the_context_unknown_until_the_next_response(tmp_path: Path, store: TokenStore) -> None:
    log = write(
        tmp_path / "t1.jsonl",
        assistant("msg_a", "2026-12-10T10:00:00Z", 10, 150_000, 0, 5),
        json.dumps({"type": "system", "subtype": "compact_boundary", "timestamp": "2026-12-10T10:01:00Z"}),
    )
    tokens = usage_of(store, [watch(log)])
    tokens.poll()
    assert tokens.context("s1") is None


def test_an_unreadable_log_marks_the_reading_stale(tmp_path: Path, store: TokenStore) -> None:
    log = write(tmp_path / "t1.jsonl", assistant("msg_a", "2026-12-10T10:00:00Z", 10, 100, 0, 5))
    tokens = usage_of(store, [watch(log)])
    tokens.poll()
    log.unlink()
    assert tokens.poll()
    context = tokens.context("s1")
    assert context is not None and context.stale and context.tokens == 110


def test_a_log_replaced_at_its_path_is_read_again_without_counting_twice(tmp_path: Path, store: TokenStore) -> None:
    log = write(tmp_path / "t1.jsonl", assistant("msg_a", "2026-12-10T10:00:00Z", 10, 100, 0, 5))
    tokens = usage_of(store, [watch(log)])
    tokens.poll()
    log.unlink()
    write(log, assistant("msg_a", "2026-12-10T10:00:00Z", 10, 100, 0, 5))  # rotated: another file, same lines
    tokens.poll()
    assert len(store.responses("s1")) == 1


# --- Codex rollouts -----------------------------------------------------------------------------------------------


def test_codex_running_totals_are_counted_as_steps_never_summed(tmp_path: Path, store: TokenStore) -> None:
    log = write(
        tmp_path / "rollout-2026-12-10T10-00-00-0199aaaa-0000-0000-0000-000000000001.jsonl",
        json.dumps({"type": "turn_context", "payload": {"model": "test-coder"}}),
        token_count("2026-12-10T10:00:00Z", 1000, 0, 100, 1000),
        token_count("2026-12-10T10:00:00Z", 1000, 0, 100, 1000),  # the same snapshot again
        token_count("2026-12-10T10:01:00Z", 2500, 900, 180, 1500),
    )
    tokens = usage_of(store, [watch(log, CODEX)])
    tokens.poll()
    rows = store.responses("s1")
    assert [(r.input, r.cache_read, r.cache_write, r.output) for r in rows] == [(1000, 0, 0, 100), (600, 900, 0, 80)]
    lifetime = totals(rows, CODEX)
    assert lifetime.input + lifetime.cache_read == 2500 and lifetime.output == 180  # the last totals, not a sum
    assert lifetime.cost_usd is None and lifetime.unpriced == 2
    context = tokens.context("s1")
    assert context is not None and context.tokens == 1500
    assert (context.threshold, context.threshold_source) == (272_000, ThresholdSource.MODEL)  # its rollout's window


def test_codex_after_a_restart_steps_from_the_totals_it_had() -> None:
    reader = CodexRolloutReader(None)
    reader.feed(token_count("2026-12-10T10:00:00Z", 1000, 0, 100, 1000).encode())
    again = CodexRolloutReader(json.loads(json.dumps(reader.state())))
    step = again.feed(token_count("2026-12-10T10:01:00Z", 1500, 0, 150, 500).encode())
    assert step is not None and (step.input, step.output) == (500, 50)


# --- thresholds ---------------------------------------------------------------------------------------------------


def test_the_threshold_is_the_window_the_owner_set_else_the_models(tmp_path: Path) -> None:
    home, reading = tmp_path / "home", ClaudeTranscriptReader(None)
    home.mkdir()
    reading.feed(assistant("msg_a", "2026-12-10T10:00:00Z", 1, 1, 1, 1).encode())
    watched = watch(tmp_path / "t.jsonl", home=home)
    assert threshold_of(watched, reading.reading()) == (1_000_000, ThresholdSource.MODEL)
    (home / "settings.json").write_text(json.dumps({"autoCompactWindow": 400_000}))
    assert threshold_of(watched, reading.reading()) == (400_000, ThresholdSource.SETTING)
    # Per model, it wins over the top-level one; a dated or [1m] key names the model too.
    per_model = {"claude-test-1[1m]": {"autoCompactWindow": 300_000}}
    (home / "settings.json").write_text(json.dumps({"autoCompactWindow": 400_000, "modelSettings": per_model}))
    assert threshold_of(watched, reading.reading()) == (300_000, ThresholdSource.SETTING)
    (home / "settings.json").write_text(json.dumps({"autoCompactWindow": "auto"}))
    assert threshold_of(watched, reading.reading()) == (1_000_000, ThresholdSource.MODEL)
    (home / "settings.json").write_text(json.dumps({"autoCompactWindow": 5000}))  # below its minimum: not taken
    assert threshold_of(watched, reading.reading())[1] == ThresholdSource.MODEL
    (home / "settings.json").write_text("{not json")
    assert threshold_of(watched, reading.reading()) == (1_000_000, ThresholdSource.MODEL)


def test_a_model_no_entry_names_takes_the_default_window_and_none_is_unknown(tmp_path: Path) -> None:
    reading = CodexRolloutReader(None).reading()
    assert threshold_of(watch(tmp_path / "t", CLAUDE), reading) == (200_000, ThresholdSource.MODEL)
    assert threshold_of(watch(tmp_path / "t", CODEX), reading) == (None, None)


def test_settings_files_stay_under_the_home_or_the_folder() -> None:
    with pytest.raises(ValueError):
        CompactSetting.model_validate({"format": "json", "files": ["/etc/passwd"]})
    with pytest.raises(ValueError):
        CompactSetting.model_validate({"format": "json", "files": ["{home}/../x.json"]})


# --- rewrites, days, prices ---------------------------------------------------------------------------------------


def row(write_: int, read: int = 0, inp: int = 0, at: datetime | None = None) -> Row:
    return Row(at or datetime(2026, 12, 10, tzinfo=UTC), "claude-test-1", inp, read, write_, 0)


def test_a_large_cache_rewrite_writes_over_50k_and_over_half_its_request() -> None:
    assert is_rewrite(row(60_000, read=40_000))
    assert not is_rewrite(row(60_000, read=70_000))  # under half of its input: a warm session growing
    assert not is_rewrite(row(40_000))  # small
    assert not is_rewrite(row(50_000))  # the rule is "more than"


def test_days_are_the_last_seven_in_the_zone_given_and_prices_an_estimate() -> None:
    zone = ZoneInfo("America/Los_Angeles")
    rows = [row(60_000, at=datetime(2026, 12, 13, 6, tzinfo=UTC)), row(10, at=datetime(2026, 12, 1, tzinfo=UTC))]
    found = days(rows, zone, date(2026, 12, 13))
    assert [d.day for d in found][0] == date(2026, 12, 7) and len(found) == 7
    assert found[-2].day == date(2026, 12, 12) and found[-2].cache_write == 60_000 and found[-2].rewrites == 1
    assert sum(d.responses for d in found) == 1  # the older one is outside the week
    assert totals([Row(rows[0].at, "claude-test-1", 1_000_000, 0, 0, 0)], CLAUDE).cost_usd == 4.0


# --- the runtime's table ------------------------------------------------------------------------------------------


def test_a_bad_entry_is_dropped_alone_and_an_unknown_reader_turns_usage_off(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.ERROR, "muxtower.tokens")
    kept = checked_usage(
        {"reader": "claude-transcript", "models": [{"match": "a", "input": -1}, {"match": "b"}],
         "compact": {"format": "yaml", "files": ["{home}/x"]}},
        "x.toml",
    )  # fmt: skip
    assert kept is not None and [m["match"] for m in kept["models"]] == ["b"] and kept["compact"] is None
    assert checked_usage({"reader": "nope"}, "x.toml") is None
    assert checked_usage("nope", "x.toml") is None
    assert len(caplog.records) == 4


# --- observed compactions and the precedence -------------------------------------------------------------------


def boundary(at: str, trigger: str, pre: int, *, precomputed: bool = False, organizations: bool = False) -> str:
    """A compaction boundary as Claude Code writes it (its keys as a real row has them, every value made up);
    `precomputed` and `preCompactOrganizations` only on some."""
    meta: dict[str, object] = {
        "trigger": trigger, "preTokens": pre, "postTokens": 9_000, "cumulativeDroppedTokens": pre - 9_000,
        "durationMs": 41_250, "preCompactDiscoveredTools": ["Read", "Edit"],
        "preservedSegment": {"headUuid": "a1", "tailUuid": "a2"}, "preservedMessages": {"count": 4},
    }  # fmt: skip
    if precomputed:
        meta["precomputed"] = True
    if organizations:
        meta["preCompactOrganizations"] = ["acme"]
    return json.dumps({
        "type": "system", "subtype": "compact_boundary", "level": "info", "parentUuid": None,
        "logicalParentUuid": "b7", "isSidechain": False, "isMeta": False, "content": "Conversation compacted",
        "timestamp": at, "uuid": "c9", "sessionId": "made-up-session", "version": "2.1.346", "compactMetadata": meta,
    })  # fmt: skip


def test_an_automatic_compaction_is_observed_for_its_model_and_a_manual_one_is_not(
    tmp_path: Path, store: TokenStore
) -> None:
    log = write(
        tmp_path / "t1.jsonl",
        assistant("msg_a", "2026-12-10T10:00:00Z", 10, 100_000, 0, 5),
        boundary("2026-12-10T10:01:00Z", "manual", 101_000),
        assistant("msg_b", "2026-12-10T10:02:00Z", 10, 20_000, 0, 5),
    )
    tokens = usage_of(store, [watch(log)])
    tokens.poll()
    context = tokens.context("s1")
    assert context is not None and context.threshold_source == ThresholdSource.MODEL  # a manual one says nothing
    write(
        log,
        boundary("2026-12-10T11:00:00Z", "auto", 455_000),
        assistant("msg_c", "2026-12-10T11:01:00Z", 10, 30_000, 0, 5),
        append=True,
    )
    tokens.poll()
    context = tokens.context("s1")
    assert context is not None and (context.threshold, context.threshold_source) == (455_000, ThresholdSource.OBSERVED)
    assert context.window == 1_000_000 and context.model == "claude-test-1"
    # Kept with the log's state: after /clear (another log) and a restart, still known for that model.
    cleared = write(tmp_path / "t2.jsonl", assistant("msg_d", "2026-12-11T09:00:00Z", 1, 9_000, 0, 1))
    again = usage_of(store, [watch(cleared)])
    again.poll()
    context = again.context("s1")
    assert context is not None and context.threshold_source == ThresholdSource.OBSERVED


def test_the_threshold_precedence_setting_observed_model_default_model(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    reader = ClaudeTranscriptReader(None)
    reader.feed(assistant("msg_a", "2026-12-10T10:00:00Z", 1, 1, 1, 1).encode())
    one = reader.reading()
    assert one is not None
    two = type(one)(one.tokens, one.at, "claude-test-2")  # a model whose "auto" the TOML guesses
    watched = watch(tmp_path / "t.jsonl", home=home)
    assert threshold_of(watched, two) == (400_000, ThresholdSource.MODEL_DEFAULT)
    before = datetime(2026, 12, 9, tzinfo=UTC)
    assert threshold_of(watched, two, observed=(380_000, before)) == (380_000, ThresholdSource.OBSERVED)
    assert threshold_of(watched, one) == (1_000_000, ThresholdSource.MODEL)
    assert threshold_of(watched, one, observed=(2_000_000, before)) == (1_000_000, ThresholdSource.OBSERVED)  # capped
    (home / "settings.json").write_text(json.dumps({"autoCompactWindow": 300_000}))
    assert threshold_of(watched, two, observed=(380_000, before)) == (300_000, ThresholdSource.SETTING)


def test_a_model_without_a_price_costs_null_never_zero() -> None:
    unpriced = [Row(datetime(2026, 12, 10, tzinfo=UTC), "claude-test-2", 1000, 0, 0, 10)]
    found = totals(unpriced, CLAUDE)
    assert found.cost_usd is None and found.unpriced == 1
    mixed = totals([*unpriced, Row(datetime(2026, 12, 10, tzinfo=UTC), "claude-test-1", 1_000_000, 0, 0, 0)], CLAUDE)
    assert mixed.cost_usd == 4.0 and mixed.unpriced == 1  # the priced part only, the rest counted as unpriced


def test_what_was_counted_goes_with_a_session_no_longer_kept(tmp_path: Path, store: TokenStore) -> None:
    log = write(tmp_path / "t1.jsonl", assistant("msg_a", "2026-12-10T10:00:00Z", 10, 100, 0, 5))
    other = write(tmp_path / "t9.jsonl", assistant("msg_z", "2026-12-10T10:00:00Z", 10, 100, 0, 5))
    tokens = usage_of(store, [watch(log), watch(other, sid="s2")])
    tokens.poll()
    assert tokens.sweep({"s1"}) == 1
    assert store.sessions() == {"s1"} and tokens.context("s2") is None


# --- a guess a context went past, and a log still being caught up with ---------------------------------------


def test_a_guess_the_context_went_past_is_passed_over_and_a_setting_is_kept_but_said_over(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    reader = ClaudeTranscriptReader(None)
    reader.feed(assistant("msg_a", "2026-12-10T10:00:00Z", 8, 487_000, 250, 1).encode())
    past = reader.reading()
    assert past is not None and past.tokens == 487_258
    past = type(past)(past.tokens, past.at, "claude-test-2")  # the TOML guesses 400k for it, the window is 1M
    watched = watch(tmp_path / "t.jsonl", home=home)
    assert threshold_of(watched, past) == (1_000_000, ThresholdSource.MODEL)
    # So does one it went past before (its largest request on the model), now smaller; an observed one still holds.
    small = type(past)(323_103, past.at, "claude-test-2")
    assert threshold_of(watched, small) == (400_000, ThresholdSource.MODEL_DEFAULT)
    assert threshold_of(watched, small, peak=487_258) == (1_000_000, ThresholdSource.MODEL)
    compacted = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    assert threshold_of(watched, small, observed=(450_000, compacted), peak=487_258) == (
        450_000,
        ThresholdSource.OBSERVED,
    )
    # The owner's setting is kept: the card is told the context is over it, its share never past 1.
    (home / "settings.json").write_text(json.dumps({"autoCompactWindow": 300_000}))
    assert threshold_of(watched, past) == (300_000, ThresholdSource.SETTING)


def test_the_card_says_over_a_setting_with_its_share_held_at_one(tmp_path: Path, store: TokenStore) -> None:
    home = tmp_path / "home"
    home.mkdir()
    (home / "settings.json").write_text(json.dumps({"autoCompactWindow": 300_000}))
    log = write(tmp_path / "t1.jsonl", assistant("msg_a", "2026-12-10T10:00:00Z", 8, 487_000, 250, 1))
    tokens = usage_of(store, [watch(log, home=home)])
    tokens.poll()
    context = tokens.context("s1")
    assert context is not None and (context.threshold, context.threshold_source) == (300_000, ThresholdSource.SETTING)
    assert context.over and context.share == 1.0
    assert tokens.detail(watch(log, home=home), UTC, "UTC").headroom == 0


def test_the_exact_case_a_context_past_the_guess_gives_the_window(tmp_path: Path, store: TokenStore) -> None:
    log = write(
        tmp_path / "t1.jsonl",
        assistant("msg_a", "2026-12-10T10:00:00Z", 8, 487_000, 250, 1).replace("claude-test-1", "claude-test-2"),
    )
    tokens = usage_of(store, [watch(log)])
    tokens.poll()
    context = tokens.context("s1")
    assert context is not None and context.tokens == 487_258
    assert (context.threshold, context.threshold_source, context.window) == (
        1_000_000,
        ThresholdSource.MODEL,
        1_000_000,
    )
    assert context.share == 0.4873 and not context.over


def test_a_log_still_read_from_its_start_shows_no_context_until_its_end(
    tmp_path: Path, store: TokenStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = [assistant(f"msg_{i}", f"2026-11-{16 + i % 9:02d}T10:00:00Z", 1, 100_000 + i, 0, 1) for i in range(40)]
    log = write(tmp_path / "t1.jsonl", *lines)
    monkeypatch.setattr("muxtower.tokens.service.READ_BUDGET", log.stat().st_size // 4)  # a few rounds to read it
    tokens = usage_of(store, [watch(log)])
    rounds = 0
    while not tokens.logs("s1") or tokens.logs("s1")[-1].offset < log.stat().st_size:
        tokens.poll()
        rounds += 1
        if tokens.logs("s1")[-1].offset < log.stat().st_size:
            assert tokens.context("s1") is None  # weeks-old readings, not the context now
            assert tokens.behind  # the next round comes sooner
            read = tokens.detail(watch(log), UTC, "UTC")
            assert read.context is None and 0 < (read.history_read or 0) < 100
    assert rounds >= 4
    context = tokens.context("s1")
    assert context is not None and context.tokens == 100_040  # the last line's, once at the end
    assert tokens.detail(watch(log), UTC, "UTC").history_read is None
    assert not tokens.behind
    write(log, assistant("msg_x", "2026-12-11T10:00:00Z", 1, 150_000, 0, 1), append=True)
    tokens.poll()
    context = tokens.context("s1")
    assert context is not None and context.tokens == 150_001  # a later line is current at once


def test_a_log_read_before_caught_up_was_kept_is_current_once_seen_at_its_end(
    tmp_path: Path, store: TokenStore
) -> None:
    log = write(tmp_path / "t1.jsonl", assistant("msg_a", "2026-12-10T10:00:00Z", 1, 100_000, 0, 1))
    tokens = usage_of(store, [watch(log)])
    tokens.poll()
    saved = tokens.logs("s1")[-1]
    older = {k: v for k, v in saved.state.items() if k not in ("caught_up", "size")}
    store.save("s1", type(saved)(saved.path, saved.thread, saved.file_id, saved.offset, older, saved.read_at), [])
    again = usage_of(store, [watch(log)])  # a daemon whose store says nothing of it (0.1.293's)
    again.poll()
    context = again.context("s1")
    assert context is not None and context.tokens == 100_001


def sessions_on(tmp_path: Path, store: TokenStore, *logs: Path, homes: list[Path | None] | None = None) -> TokenUsage:
    watched = [watch(log, home=(homes or [None] * len(logs))[i], sid=f"s{i + 1}") for i, log in enumerate(logs)]
    return usage_of(store, watched)


def test_another_sessions_context_past_the_guess_leaves_this_ones_guess(tmp_path: Path, store: TokenStore) -> None:
    two = lambda line: line.replace("claude-test-1", "claude-test-2")  # noqa: E731  the TOML guesses 400k for it
    past = write(tmp_path / "t1.jsonl", two(assistant("msg_a", "2026-12-10T10:00:00Z", 8, 487_000, 250, 1)))
    small = write(tmp_path / "t2.jsonl", two(assistant("msg_b", "2026-12-10T10:00:00Z", 8, 120_000, 0, 1)))
    tokens = sessions_on(tmp_path, store, past, small)
    tokens.poll()
    first, second = tokens.context("s1"), tokens.context("s2")
    assert first is not None and (first.threshold, first.threshold_source) == (1_000_000, ThresholdSource.MODEL)
    # It may have a window of its own not read here: the other keeps the guess.
    assert second is not None and (second.threshold, second.threshold_source) == (
        400_000,
        ThresholdSource.MODEL_DEFAULT,
    )


def test_an_automatic_compaction_in_one_session_is_evidence_for_the_others_unless_it_had_a_setting(
    tmp_path: Path, store: TokenStore
) -> None:
    compacted = write(
        tmp_path / "t1.jsonl",
        assistant("msg_a", "2026-12-10T10:00:00Z", 8, 300_000, 0, 1),
        boundary("2026-12-10T10:05:00Z", "auto", 355_000),
        assistant("msg_b", "2026-12-10T10:06:00Z", 8, 20_000, 0, 1),
    )
    other = write(tmp_path / "t2.jsonl", assistant("msg_c", "2026-12-10T11:00:00Z", 8, 90_000, 0, 1))
    tokens = sessions_on(tmp_path, store, compacted, other)
    tokens.poll()
    context = tokens.context("s2")
    assert context is not None and (context.threshold, context.threshold_source) == (355_000, ThresholdSource.OBSERVED)
    # The same compaction in a session whose owner set its window says nothing of the others.
    home = tmp_path / "home"
    home.mkdir()
    (home / "settings.json").write_text(json.dumps({"autoCompactWindow": 360_000}))
    again = TokenStore(Database(tmp_path / "again.db"))
    again.db.migrate()
    tokens = sessions_on(tmp_path, again, compacted, other, homes=[home, None])
    tokens.poll()
    first = tokens.context("s1")
    assert first is not None and first.threshold_source == ThresholdSource.SETTING
    context = tokens.context("s2")
    assert context is not None and context.threshold_source == ThresholdSource.MODEL


def test_the_reading_thread_is_lowered_on_linux_only(monkeypatch: pytest.MonkeyPatch) -> None:
    from muxtower.tokens import service

    calls: list[tuple[int, int, int]] = []
    monkeypatch.setattr(service.os, "getpriority", lambda which, who: 0, raising=False)
    monkeypatch.setattr(
        service.os, "setpriority", lambda which, who, value: calls.append((which, who, value)), raising=False
    )
    monkeypatch.setattr(service.sys, "platform", "darwin")
    service._lower_priority()
    assert calls == []  # a thread id there is not a process id: it could name another process
    monkeypatch.setattr(service.sys, "platform", "linux")
    service._lower_priority()
    assert [(who, value) for _, who, value in calls] == [(service.threading.get_native_id(), service.NICER)]


def test_a_slow_round_halves_the_next_ones_budget_and_quick_ones_bring_it_back(
    tmp_path: Path, store: TokenStore
) -> None:
    from muxtower.tokens import service

    log = write(tmp_path / "t1.jsonl", assistant("msg_a", "2026-12-10T10:00:00Z", 1, 100, 0, 1))
    tokens = usage_of(store, [watch(log)])
    ticks = iter([0.0, 0.9, 1.0, 1.8, 2.0, 2.1, 3.0, 3.1])
    tokens.clock = lambda: next(ticks)
    tokens.poll()
    assert tokens.budget == service.READ_BUDGET // 2
    tokens.poll()
    assert tokens.budget == service.READ_BUDGET // 4
    tokens.poll()
    tokens.poll()
    assert tokens.budget == service.READ_BUDGET


def test_a_line_longer_than_a_halved_round_is_still_read_whole(
    tmp_path: Path, store: TokenStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    big = assistant("msg_a", "2026-12-10T10:00:00Z", 1, 200_000, 0, 1, note="x" * 5000)
    log = write(tmp_path / "t1.jsonl", big, assistant("msg_b", "2026-12-10T10:01:00Z", 1, 210_000, 0, 1))
    tokens = usage_of(store, [watch(log)])
    tokens.budget = 1000  # a slow machine's round: less than the first line
    tokens.clock = lambda: 0.0
    tokens.poll()
    tokens.poll()
    context = tokens.context("s1")
    assert context is not None and context.tokens == 210_001
    assert len(store.responses("s1")) == 2


def test_a_long_read_is_kept_in_short_transactions(tmp_path: Path, store: TokenStore) -> None:
    from muxtower.tokens import store as store_module

    lines = [assistant(f"msg_{i}", "2026-12-10T10:00:00Z", 1, 1000 + i, 0, 1) for i in range(1203)]
    log = write(tmp_path / "t1.jsonl", *lines)
    commits = 0
    real = store.db.connect

    def counted():  # type: ignore[no-untyped-def]
        nonlocal commits
        commits += 1
        return real()

    store.db.connect = counted  # type: ignore[method-assign]
    usage_of(store, [watch(log)]).poll()
    store.db.connect = real  # type: ignore[method-assign]
    assert store_module.CHUNK == 500
    assert len(store.responses("s1")) == 1203
    assert commits >= 3  # 500, 500, 203 (and the reads around them)


def compactions_of(*lines: str) -> dict[str, tuple[int, datetime]]:
    reader = ClaudeTranscriptReader(None)
    for line in lines:
        reader.feed(line.encode())
    return ClaudeTranscriptReader(reader.state()).observed()  # and as kept between reads


def test_the_latest_of_several_automatic_compactions_is_observed_not_the_largest() -> None:
    seen = compactions_of(
        assistant("msg_a", "2026-12-10T08:00:00Z", 8, 300_000, 0, 1),
        boundary("2026-12-10T08:05:00Z", "auto", 470_000),
        assistant("msg_b", "2026-12-10T09:00:00Z", 8, 300_000, 0, 1),
        boundary("2026-12-10T09:05:00Z", "auto", 441_000, organizations=True),
        assistant("msg_c", "2026-12-10T10:00:00Z", 8, 300_000, 0, 1),
        boundary("2026-12-10T10:05:00Z", "auto", 412_000),
        assistant("msg_d", "2026-12-10T10:06:00Z", 8, 30_000, 0, 1),
    )
    assert seen == {"claude-test-1": (412_000, datetime(2026, 12, 10, 10, 5, tzinfo=UTC))}


def test_a_precomputed_or_manual_compaction_is_not_observed() -> None:
    # A precomputed one is put in where the context had got to (near the window): not where it was set to compact.
    seen = compactions_of(
        assistant("msg_a", "2026-12-10T08:00:00Z", 8, 300_000, 0, 1),
        boundary("2026-12-10T08:05:00Z", "auto", 410_000),
        assistant("msg_b", "2026-12-10T09:00:00Z", 8, 300_000, 0, 1),
        boundary("2026-12-10T09:05:00Z", "auto", 960_000, precomputed=True),
        assistant("msg_c", "2026-12-10T10:00:00Z", 8, 300_000, 0, 1),
        boundary("2026-12-10T10:05:00Z", "manual", 560_000),
    )
    assert seen == {"claude-test-1": (410_000, datetime(2026, 12, 10, 8, 5, tzinfo=UTC))}


def test_a_compaction_is_proved_wrong_only_by_a_larger_context_after_it_in_its_own_log() -> None:
    compacted = boundary("2026-12-10T08:05:00Z", "auto", 400_000)
    before = assistant("msg_a", "2026-12-10T08:00:00Z", 8, 300_000, 0, 1)
    # Larger contexts before it (the 487k that led there) say nothing of it.
    early = assistant("msg_0", "2026-12-10T07:00:00Z", 8, 487_000, 250, 1)
    assert compactions_of(early, before, compacted, assistant("msg_b", "2026-12-10T09:00:00Z", 8, 380_000, 0, 1))
    # One past it after it, before the next, does: that agent compacts elsewhere.
    past = assistant("msg_b", "2026-12-10T09:00:00Z", 8, 487_000, 250, 1)
    assert compactions_of(before, compacted, past) == {}
    # The next automatic compaction is a new fact, its own.
    again = boundary("2026-12-10T09:05:00Z", "auto", 490_000)
    assert compactions_of(before, compacted, past, again) == {
        "claude-test-1": (490_000, datetime(2026, 12, 10, 9, 5, tzinfo=UTC))
    }


def test_a_compaction_before_any_response_of_its_log_is_the_next_responses_model() -> None:
    seen = compactions_of(
        boundary("2026-12-10T08:05:00Z", "auto", 405_000),
        assistant("msg_a", "2026-12-10T08:06:00Z", 8, 30_000, 0, 1),
    )
    assert seen == {"claude-test-1": (405_000, datetime(2026, 12, 10, 8, 5, tzinfo=UTC))}


def test_a_compaction_row_missing_keys_or_of_odd_types_is_passed_over() -> None:
    before = assistant("msg_a", "2026-12-10T08:00:00Z", 8, 300_000, 0, 1)
    odd = [
        json.dumps({"type": "system", "subtype": "compact_boundary", "timestamp": "2026-12-10T08:05:00Z"}),
        json.dumps({"type": "system", "subtype": "compact_boundary", "compactMetadata": "auto"}),
        json.dumps({"type": "system", "subtype": "compact_boundary", "compactMetadata": {"trigger": "auto"}}),
        json.dumps(
            {
                "type": "system",
                "subtype": "compact_boundary",
                "compactMetadata": {"trigger": "auto", "preTokens": "400000"},
            }
        ),  # fmt: skip
        json.dumps(
            {
                "type": "system",
                "subtype": "compact_boundary",
                "compactMetadata": {"trigger": ["auto"], "preTokens": 400_000},
            }
        ),  # fmt: skip
    ]
    for line in odd:
        assert compactions_of(before, line) == {}


def test_a_compaction_kept_by_the_last_release_is_still_proved_wrong_by_its_logs_reading_since() -> None:
    kept = {
        "tokens": 487_258, "at": "2026-12-10T09:00:00+00:00", "model": "claude-test-1",
        "observed": {"claude-test-1": {"tokens": 400_000, "at": "2026-12-10T08:05:00+00:00"}},
    }  # fmt: skip
    assert ClaudeTranscriptReader(kept).observed() == {}
    kept["tokens"] = 300_000
    assert ClaudeTranscriptReader(kept).observed() == {
        "claude-test-1": (400_000, datetime(2026, 12, 10, 8, 5, tzinfo=UTC))
    }


def test_a_session_that_went_past_the_guess_before_keeps_it_passed_over_once_its_context_is_smaller(
    tmp_path: Path, store: TokenStore
) -> None:
    two = lambda line: line.replace("claude-test-1", "claude-test-2")  # noqa: E731  the TOML guesses 400k for it
    log = write(
        tmp_path / "t1.jsonl",
        two(assistant("msg_a", "2026-12-10T08:00:00Z", 8, 487_000, 250, 1)),
        boundary("2026-12-10T08:05:00Z", "manual", 487_258),
        two(assistant("msg_b", "2026-12-10T09:00:00Z", 3, 323_000, 100, 1)),
    )
    tokens = usage_of(store, [watch(log)])
    tokens.poll()
    context = tokens.context("s1")
    assert context is not None and context.tokens == 323_103
    assert (context.threshold, context.threshold_source) == (1_000_000, ThresholdSource.MODEL)
    # Its largest request is the session's, every thread's: read again from the store after a restart.
    other = write(tmp_path / "t2.jsonl", two(assistant("msg_c", "2026-12-10T10:00:00Z", 3, 120_000, 0, 1)))
    again = usage_of(store, [watch(other)])
    again.poll()
    context = again.context("s1")
    assert context is not None and context.threshold_source == ThresholdSource.MODEL
    # Another session on the model keeps the guess.
    fresh = TokenStore(Database(tmp_path / "fresh.db"))
    fresh.db.migrate()
    alone = usage_of(fresh, [watch(other, sid="s2")])
    alone.poll()
    context = alone.context("s2")
    assert context is not None and context.threshold_source == ThresholdSource.MODEL_DEFAULT


def test_three_automatic_compactions_near_the_guess_give_the_latest_observed(tmp_path: Path, store: TokenStore) -> None:
    two = lambda line: line.replace("claude-test-1", "claude-test-2")  # noqa: E731
    log = write(
        tmp_path / "t1.jsonl",
        two(assistant("msg_a", "2026-12-10T06:00:00Z", 8, 487_000, 250, 1)),
        boundary("2026-12-10T06:05:00Z", "auto", 470_100),
        two(assistant("msg_b", "2026-12-10T07:00:00Z", 8, 300_000, 0, 1)),
        boundary("2026-12-10T07:05:00Z", "auto", 452_300),
        two(assistant("msg_c", "2026-12-10T08:00:00Z", 8, 300_000, 0, 1)),
        boundary("2026-12-10T08:05:00Z", "auto", 411_900),
        two(assistant("msg_d", "2026-12-10T09:00:00Z", 3, 323_000, 100, 1)),
    )
    tokens = usage_of(store, [watch(log)])
    tokens.poll()
    context = tokens.context("s1")
    assert context is not None
    assert (context.threshold, context.threshold_source) == (411_900, ThresholdSource.OBSERVED)


def test_a_sessions_own_compaction_comes_before_a_later_one_of_another(tmp_path: Path, store: TokenStore) -> None:
    mine = write(
        tmp_path / "t1.jsonl",
        assistant("msg_a", "2026-12-10T08:00:00Z", 8, 300_000, 0, 1),
        boundary("2026-12-10T08:05:00Z", "auto", 420_000),
        assistant("msg_b", "2026-12-10T08:06:00Z", 8, 20_000, 0, 1),
    )
    theirs = write(
        tmp_path / "t2.jsonl",
        assistant("msg_c", "2026-12-10T09:00:00Z", 8, 300_000, 0, 1),
        boundary("2026-12-10T09:05:00Z", "auto", 355_000),
        assistant("msg_d", "2026-12-10T09:06:00Z", 8, 20_000, 0, 1),
    )
    tokens = sessions_on(tmp_path, store, mine, theirs)
    tokens.poll()
    first, second = tokens.context("s1"), tokens.context("s2")
    assert first is not None and (first.threshold, first.threshold_source) == (420_000, ThresholdSource.OBSERVED)
    assert second is not None and second.threshold == 355_000


def test_another_sessions_compaction_this_one_went_past_is_not_borrowed(tmp_path: Path) -> None:
    watched = watch(tmp_path / "t.jsonl")
    at = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    now = Reading(150_000, datetime(2026, 12, 10, 10, 0, tzinfo=UTC), "claude-test-2")  # the TOML guesses 400k
    borrowed = (355_000, at)
    # Below this session's largest request on the model: it compacts elsewhere (a window set where it is not read).
    assert threshold_of(watched, now, peak=380_000, borrowed=borrowed) == (400_000, ThresholdSource.MODEL_DEFAULT)
    assert threshold_of(watched, now, peak=487_000, borrowed=borrowed) == (1_000_000, ThresholdSource.MODEL)
    # Or below its context now, with no largest request known (a reader whose responses are not requests).
    big = Reading(360_000, now.at, "claude-test-2")
    assert threshold_of(watched, big, borrowed=borrowed) == (400_000, ThresholdSource.MODEL_DEFAULT)
    # Above both: borrowed.
    assert threshold_of(watched, now, peak=300_000, borrowed=borrowed) == (355_000, ThresholdSource.OBSERVED)
    # Its own compaction is not checked against its peak here (its reader tested it against its log): kept.
    assert threshold_of(watched, now, observed=(355_000, at), peak=380_000, borrowed=borrowed) == (
        355_000,
        ThresholdSource.OBSERVED,
    )


def test_a_session_that_went_past_another_ones_compaction_does_not_borrow_it(tmp_path: Path, store: TokenStore) -> None:
    two = lambda line: line.replace("claude-test-1", "claude-test-2")  # noqa: E731  the TOML guesses 400k for it
    theirs = write(
        tmp_path / "t1.jsonl",
        two(assistant("msg_a", "2026-12-10T08:00:00Z", 8, 300_000, 0, 1)),
        boundary("2026-12-10T08:05:00Z", "auto", 355_000),
        two(assistant("msg_b", "2026-12-10T08:06:00Z", 8, 20_000, 0, 1)),
    )
    # Raised where it is not read: ran to 380k without compacting, now back at 150k after a manual compaction.
    mine = write(
        tmp_path / "t2.jsonl",
        two(assistant("msg_c", "2026-12-10T09:00:00Z", 8, 380_000, 0, 1)),
        boundary("2026-12-10T09:05:00Z", "manual", 380_009),
        two(assistant("msg_d", "2026-12-10T09:06:00Z", 8, 150_000, 0, 1)),
    )
    fresh = write(tmp_path / "t3.jsonl", two(assistant("msg_e", "2026-12-10T10:00:00Z", 8, 90_000, 0, 1)))
    tokens = sessions_on(tmp_path, store, theirs, mine, fresh)
    tokens.poll()
    own, past, other = tokens.context("s1"), tokens.context("s2"), tokens.context("s3")
    assert own is not None and (own.threshold, own.threshold_source) == (355_000, ThresholdSource.OBSERVED)
    assert past is not None and (past.threshold, past.threshold_source) == (400_000, ThresholdSource.MODEL_DEFAULT)
    assert not past.over
    assert other is not None and (other.threshold, other.threshold_source) == (355_000, ThresholdSource.OBSERVED)


# --- the prompt cache and a fresh start's size ---------------------------------------------------------------------


def cached(mid: str, at: str, read: int, write_: int, *, five: int = 0, hour: int = 0) -> str:
    """A response whose usage says how long what it wrote is kept (`cache_creation`)."""
    line = json.loads(assistant(mid, at, 2, read, write_, 10))
    line["message"]["usage"]["cache_creation"] = {"ephemeral_5m_input_tokens": five, "ephemeral_1h_input_tokens": hour}
    return json.dumps(line)


def ttl_of(*lines: str) -> int | None:
    reader = ClaudeTranscriptReader()
    for line in lines:
        reader.feed(line.encode())
    return ClaudeTranscriptReader(reader.state()).cache_ttl()  # as kept, read again


def test_the_cache_ttl_is_the_latest_writes_and_the_shorter_of_two() -> None:
    assert ttl_of(cached("m1", "2026-12-10T10:00:00Z", 0, 5_000, hour=5_000)) == 3600
    assert ttl_of(cached("m1", "2026-12-10T10:00:00Z", 0, 5_000, five=5_000)) == 300
    assert ttl_of(cached("m1", "2026-12-10T10:00:00Z", 0, 5_000, five=1_000, hour=4_000)) == 300
    # a response that only read keeps the TTL of the last that wrote
    hour_then_read = (cached("m1", "2026-12-10T10:00:00Z", 0, 5_000, hour=5_000),
                      cached("m2", "2026-12-10T10:01:00Z", 5_000, 0))  # fmt: skip
    assert ttl_of(*hour_then_read) == 3600
    assert ttl_of(assistant("m1", "2026-12-10T10:00:00Z", 2, 0, 5_000, 10)) is None  # its log does not say
    odd = json.loads(cached("m1", "2026-12-10T10:00:00Z", 0, 5_000))
    odd["message"]["usage"]["cache_creation"] = {"ephemeral_1h_input_tokens": "many"}
    assert ttl_of(json.dumps(odd)) is None
    assert CodexRolloutReader().cache_ttl() is None


def test_the_card_says_when_the_cache_goes_and_whether_writing_it_costs_more(tmp_path: Path, store: TokenStore) -> None:
    log = write(tmp_path / "t1.jsonl", cached("m1", "2026-12-10T10:00:00Z", 100_000, 30_000, hour=30_000))
    tokens = usage_of(store, [watch(log, CLAUDE.model_copy(update={"cache_write_premium": True}))])
    tokens.poll()
    context = tokens.context("s1")
    assert context is not None and context.cache is not None
    assert context.cache.ttl_seconds == 3600 and context.cache.premium
    assert context.cache.expires_at == datetime(2026, 12, 10, 11, 0, tzinfo=UTC)
    plain = write(tmp_path / "t2.jsonl", assistant("m1", "2026-12-10T10:00:00Z", 2, 0, 5_000, 10))
    other = usage_of(store, [watch(plain, sid="s2")])
    other.poll()
    said = other.context("s2")
    assert said is not None and said.cache is None  # no TTL in its log: nothing shown


def test_a_fresh_start_is_sized_by_the_latest_first_turn_or_first_response_after_a_compaction(
    tmp_path: Path, store: TokenStore
) -> None:
    first = write(
        tmp_path / "t1.jsonl",
        assistant("m1", "2026-12-10T10:00:00Z", 2, 0, 24_000, 10),  # its first turn
        assistant("m2", "2026-12-10T10:05:00Z", 2, 300_000, 1_000, 10),
    )
    watched = [watch(first)]
    tokens = usage_of(store, watched)
    tokens.poll()
    context = tokens.context("s1")
    assert context is not None and context.fresh_start_tokens == 24_002
    write(first, boundary("2026-12-10T11:00:00Z", "manual", 301_000),
          assistant("m3", "2026-12-10T11:01:00Z", 2, 0, 31_000, 10),  # after the compaction: its summary in it
          assistant("m4", "2026-12-10T11:05:00Z", 2, 60_000, 1_000, 10), append=True)  # fmt: skip
    tokens.poll()
    context = tokens.context("s1")
    assert context is not None and context.fresh_start_tokens == 31_002
    cleared = write(tmp_path / "t2.jsonl", assistant("m5", "2026-12-10T12:00:00Z", 2, 0, 19_000, 10))
    watched[0] = watch(cleared)  # a /clear: a new conversation, whose first turn is the latest
    tokens.poll()
    context = tokens.context("s1")
    assert context is not None and context.fresh_start_tokens == 19_002
    again = usage_of(store, watched)  # a restart: from the store and the kept state
    again.poll()
    context = again.context("s1")
    assert context is not None and context.fresh_start_tokens == 19_002


def test_public_steps_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: TokenStore) -> None:
    from muxtower.agents.agy_files import LOGS, PUBLIC, default_home
    from muxtower.runtimes.spec import load_runtimes

    monkeypatch.setenv("HOME", str(tmp_path))
    spec = load_runtimes(None)["antigravity"].config.usage
    assert spec is not None
    directory = default_home().joinpath("brain", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", *LOGS)
    directory.mkdir(parents=True)
    step = dict(
        type="PLANNER_RESPONSE",
        source="MODEL",
        step_index=0,
        created_at="2026-12-10T05:23:21Z",
        model="test-model",
        input_tokens=3480,
        cache_read_tokens=7442,
        output_tokens=211,
    )
    line = json.dumps(step)
    log = write(
        directory / PUBLIC,
        line,
        line,
        json.dumps(dict(step, type="CHECKPOINT", step_index=1)),
        json.dumps(dict(step, step_index=True)),
        json.dumps(dict(step, step_index=2, input_tokens=-1)),
        "bad json",
    )
    watched = [watch(log, spec)]
    tokens = usage_of(store, watched)
    assert tokens.poll()
    assert [(r.input, r.cache_read, r.cache_write, r.output) for r in store.responses("s1")] == [(3480, 7442, 0, 211)]
    context = tokens.context("s1")
    assert context and context.tokens == 10922
    write(log, json.dumps(dict(step, step_index=3)), append=True)
    usage_of(store, watched).poll()
    assert len(store.responses("s1")) == 2
    private = write(directory / "transcript_full.jsonl", json.dumps(dict(step, step_index=4)))
    log.unlink()
    log.symlink_to(private)
    tokens.poll()
    assert len(store.responses("s1")) == 2
    log.unlink()
    log.hardlink_to(private)
    usage_of(store, watched).poll()
    assert len(store.responses("s1")) == 2


def test_agy_checkpoint_compaction_and_model_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, store: TokenStore
) -> None:
    from muxtower.agents.agy_files import LOGS, PUBLIC, default_home
    from muxtower.runtimes.spec import load_runtimes

    monkeypatch.setenv("HOME", str(tmp_path))
    spec = load_runtimes(None)["antigravity"].config.usage
    assert spec is not None
    directory = default_home().joinpath("brain", "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", *LOGS)
    directory.mkdir(parents=True)
    before = dict(
        type="PLANNER_RESPONSE",
        source="MODEL",
        step_index=10,
        created_at="2026-12-21T23:30:00Z",
        model="gemini-4-neon-high",
        input_tokens=40_000,
        cache_read_tokens=260_000,
        output_tokens=1_200,
    )
    checkpoint = dict(
        type="CHECKPOINT",
        source="SYSTEM",
        status="DONE",
        step_index=11,
        created_at="2026-12-21T23:38:58Z",
        input_tokens=40_000,
        cache_read_tokens=260_000,
        output_tokens=1_200,
        content="# Resuming from a compaction",
    )
    after = dict(
        type="PLANNER_RESPONSE",
        source="MODEL",
        step_index=12,
        created_at="2026-12-21T23:40:00Z",
        model="gemini-4-neon-high",
        input_tokens=18_000,
        cache_read_tokens=12_000,
        output_tokens=400,
    )
    log = write(directory / PUBLIC, json.dumps(before), json.dumps(checkpoint), json.dumps(after))
    watched = [watch(log, spec)]
    tokens = usage_of(store, watched)
    assert tokens.poll()
    for model, window in (("gemini-helium-xhigh", 512_000), ("claude-sonnet-5-5-high", 840_000)):
        assert (entry := spec.model(model)) and (entry.context_window, entry.auto_compact) == (window, window)
    assert spec.model("some-other-model") is None
    # Checkpoint does not double-count tokens.
    assert len(store.responses("s1")) == 2
    context = tokens.context("s1")
    assert context is not None
    assert context.tokens == 30_000
    assert context.window == 512_000
    assert context.threshold == 300_000
    assert context.threshold_source == "observed"
    assert context.fresh_start_tokens == 30_000
    # Survives daemon restart via persisted reader state.
    reloaded = usage_of(store, watched)
    reloaded.poll()
    again = reloaded.context("s1")
    assert again is not None and again.threshold == 300_000 and again.fresh_start_tokens == 30_000
