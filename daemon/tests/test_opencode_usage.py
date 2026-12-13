"""OpenCode's token usage (`opencode-store`, tokens/readers.py) from a made-up store: OpenCode's schema, made-up
rows, dummy token tables. Each model call's step once across rounds and a restart, its context the call's total,
a compaction's summary call no context, an automatic compaction observed; the cursor in the order parts were
written (one millisecond, an id that wrapped); a /new keeps what was counted; a store missing or unreadable reads
nothing; the token tables never read; the runtime's models exact, from OpenCode's catalogue."""

import json
import logging
import sqlite3
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI

from muxtower.infra.db import Database
from muxtower.sources.opencode import store_db
from muxtower.tokens import service as token_service
from muxtower.tokens.models import ThresholdSource
from muxtower.tokens.readers import OpenCodeStoreReader
from muxtower.tokens.service import TokenUsage, Watched
from muxtower.tokens.spec import UsageConfig, checked_usage
from muxtower.tokens.store import TokenStore
from tests.fakes import FakeTmux
from tests.test_linked_answers import Server, _up, status
from tests.test_linked_archive import SCHEMA
from tests.test_linked_state import RUNTIME, created

MODEL = "acme/model-1"
USAGE = UsageConfig.model_validate(
    {
        "reader": "opencode-store",
        "models": [
            {"match": MODEL, "exact": True, "context_window": 200_000, "auto_compact": 168_000, "input": 1,
             "cache_read": 0.1, "cache_write": 1.25, "output": 5},
        ],
    }
)  # fmt: skip
T0 = 1_797_000_000_000  # ms


def pid(ms: int, counter: int = 1, rest: str = "AAAAAAAAAAAAAA") -> str:
    """A part id as OpenCode makes one: 12 hex digits of ms * 4096 + a counter (its low 48 bits), then random."""
    return "prt_" + format((ms * 4096 + counter) & (2**48 - 1), "012x") + rest


class Store:
    """A made-up OpenCode store: its schema, its token tables with dummy values."""

    def __init__(self, path: Path) -> None:
        self.path = path
        db = sqlite3.connect(path)
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        db.execute("INSERT INTO account VALUES ('acc', 'someone@example.com', 'dummy-access')")
        db.execute("INSERT INTO credential VALUES ('cred', 'acme', 'dummy-secret')")
        db.commit()
        db.close()

    def message(self, mid: str, session: str, model: str | None = MODEL, **extra: Any) -> str:
        data: dict[str, Any] = {"role": "assistant", **extra}
        if model:
            data["providerID"], data["modelID"] = model.split("/", 1)
        self._run("INSERT INTO message VALUES (?, ?, ?, ?, ?)", (mid, session, T0, T0, json.dumps(data)))
        return mid

    def step(self, part: str, mid: str, session: str, at: int, inp: int, read: int = 0, write: int = 0,
             out: int = 0, reasoning: int = 0) -> None:  # fmt: skip
        tokens = {"input": inp, "output": out, "reasoning": reasoning, "cache": {"read": read, "write": write}}
        self.part(part, mid, session, at, {"type": "step-finish", "reason": "stop", "cost": 0.5, "tokens": tokens})

    def part(self, part: str, mid: str, session: str, at: int, data: dict[str, Any]) -> None:
        self._run("INSERT INTO part VALUES (?, ?, ?, ?, ?)", (part, mid, session, at, json.dumps(data)))

    def locator(self, session: str) -> str:
        return f"{self.path}#{session}"

    def _run(self, sql: str, args: tuple[Any, ...]) -> None:
        db = sqlite3.connect(self.path)
        db.execute(sql, args)
        db.commit()
        db.close()


@pytest.fixture
def opencode(tmp_path: Path) -> Store:
    return Store(tmp_path / "opencode.db")


@pytest.fixture
def tokens(tmp_path: Path) -> TokenStore:
    db = Database(tmp_path / "state.db")
    db.migrate()
    return TokenStore(db)


def watch(store: Store, session: str = "ses_a", *also: str, sid: str = "s1", usage: UsageConfig = USAGE) -> Watched:
    return Watched(sid, usage, store.locator(session), session, "OpenCode store", None, None,
                   tuple(store.locator(s) for s in also))  # fmt: skip


def usage_of(tokens: TokenStore, *watched: Watched) -> TokenUsage:
    return TokenUsage(tokens, lambda: list(watched))


# --- what is counted ---------------------------------------------------------------------------------------------


def test_each_step_is_a_response_counted_once_across_rounds_and_a_restart(opencode: Store, tokens: TokenStore) -> None:
    m = opencode.message("msg_1", "ses_a")
    opencode.step(pid(T0), m, "ses_a", T0, inp=100, read=1000, write=50, out=20, reasoning=30)
    opencode.part(pid(T0, 2), m, "ses_a", T0, {"type": "text", "text": "Here is the plan."})  # no usage
    watched = watch(opencode)
    usage = usage_of(tokens, watched)
    usage.poll()
    opencode.step(pid(T0 + 5), m, "ses_a", T0 + 5, inp=10, read=1200, out=5)
    usage.poll()
    usage_of(tokens, watched).poll()  # a restart: goes on from its cursor
    rows = tokens.responses("s1")
    assert [(r.model, r.input, r.cache_read, r.cache_write, r.output) for r in rows] == [
        (MODEL, 100, 1000, 50, 50),  # reasoning is billed as output
        (MODEL, 10, 1200, 0, 5),
    ]
    context = usage.context("s1")
    assert context is not None and context.tokens == 10 + 1200 + 5  # the last call's total, output included
    assert (context.window, context.threshold, context.threshold_source) == (
        200_000,
        168_000,
        ThresholdSource.MODEL_DEFAULT,
    )
    detail = usage.detail(watched, ZoneInfo("UTC"), "UTC")
    assert detail.lifetime.cost_usd is not None  # priced from the runtime's list prices: an estimate


def test_a_model_not_listed_has_no_cost_and_no_share(opencode: Store, tokens: TokenStore) -> None:
    m = opencode.message("msg_1", "ses_a", model="acme/model-2")
    opencode.step(pid(T0), m, "ses_a", T0, inp=100, out=20)
    watched = watch(opencode)
    usage = usage_of(tokens, watched)
    usage.poll()
    context = usage.context("s1")
    assert context is not None and (context.tokens, context.threshold, context.share) == (120, None, None)
    assert usage.detail(watched, ZoneInfo("UTC"), "UTC").lifetime.cost_usd is None  # unknown, never 0


def test_a_compactions_summary_call_is_usage_but_no_context_and_an_automatic_one_is_observed(
    opencode: Store, tokens: TokenStore
) -> None:
    m = opencode.message("msg_1", "ses_a")
    opencode.step(pid(T0), m, "ses_a", T0, inp=5000, read=150_000, out=1000)  # 156k: where it compacted
    opencode.part(pid(T0 + 1), opencode.message("msg_2", "ses_a", model=None), "ses_a", T0 + 1,
                  {"type": "compaction", "auto": True})  # fmt: skip
    summary = opencode.message("msg_3", "ses_a", summary=True)
    opencode.step(pid(T0 + 2), summary, "ses_a", T0 + 2, inp=170_000, out=4000)  # it reads all it compacts
    usage = usage_of(tokens, watch(opencode))
    usage.poll()
    assert len(tokens.responses("s1")) == 2  # the summary call is counted
    assert usage.context("s1") is None  # unknown until the next call
    opencode.step(pid(T0 + 3), opencode.message("msg_4", "ses_a"), "ses_a", T0 + 3, inp=9000, out=100)
    usage.poll()
    context = usage.context("s1")
    assert context is not None and context.tokens == 9100
    assert (context.threshold, context.threshold_source) == (156_000, ThresholdSource.OBSERVED)


def test_a_compaction_by_hand_or_after_an_overflow_error_is_not_observed() -> None:
    reader = OpenCodeStoreReader()
    for n, (auto, overflow) in enumerate([(False, None), (True, True)]):
        step = store_db.UsagePart(pid(T0 + 2 * n), T0 + 2 * n, {"type": "step-finish", "tokens": {"input": 90_000}},
                                  {"providerID": "acme", "modelID": "model-1"})  # fmt: skip
        reader.feed_part(step)
        said: dict[str, Any] = {"type": "compaction", "auto": auto}
        if overflow is not None:
            said["overflow"] = overflow
        reader.feed_part(store_db.UsagePart(pid(T0 + 2 * n + 1), T0 + 2 * n + 1, said, {}))
    assert reader.observed() == {} and reader.reading() is not None and reader.reading().tokens is None  # type: ignore[union-attr]


# --- the cursor --------------------------------------------------------------------------------------------------


def test_parts_written_in_one_millisecond_are_read_in_order_one_batch_at_a_time(
    opencode: Store, tokens: TokenStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(token_service, "STORE_BATCH", 1)
    m = opencode.message("msg_1", "ses_a")
    # The same millisecond: OpenCode's counter orders them; their random tails would sort the other way.
    opencode.step(pid(T0, 2, "AAAAAAAAAAAAAA"), m, "ses_a", T0, inp=2)
    opencode.step(pid(T0, 1, "zzzzzzzzzzzzzz"), m, "ses_a", T0, inp=1)
    usage = usage_of(tokens, watch(opencode))
    for _ in range(3):
        usage.poll()
    assert [r.input for r in tokens.responses("s1", "ses_a")] == [1, 2]
    context = usage.context("s1")
    assert context is not None and context.tokens == 2  # the later one


def test_a_part_whose_id_wrapped_below_the_cursor_is_still_read(opencode: Store, tokens: TokenStore) -> None:
    m = opencode.message("msg_1", "ses_a")
    wrap = 2**36  # ms: OpenCode's ids keep 48 bits of ms * 4096, so they start again from 0 this often
    before = wrap - 10
    opencode.step(pid(before), m, "ses_a", before, inp=1)
    usage = usage_of(tokens, watch(opencode))
    usage.poll()
    after = wrap + 10
    assert pid(after) < pid(before)  # the newer id sorts first
    opencode.step(pid(after), m, "ses_a", after, inp=2)
    usage.poll()
    assert sorted(r.input for r in tokens.responses("s1")) == [1, 2]


# --- which conversations -----------------------------------------------------------------------------------------


def test_after_a_new_both_conversations_stay_counted_and_the_ring_follows_the_current(
    opencode: Store, tokens: TokenStore
) -> None:
    opencode.step(pid(T0), opencode.message("msg_1", "ses_a"), "ses_a", T0, inp=50_000)
    usage = usage_of(tokens, watch(opencode))
    usage.poll()
    # /new: the pane shows ses_b; what ses_a still writes (its last call ending) is read there too.
    opencode.step(pid(T0 + 1), opencode.message("msg_2", "ses_a"), "ses_a", T0 + 1, inp=60_000)
    opencode.step(pid(T0 + 2), opencode.message("msg_3", "ses_b"), "ses_b", T0 + 2, inp=700)
    usage = usage_of(tokens, watch(opencode, "ses_b", "ses_a"))
    usage.poll()
    assert sorted(r.input for r in tokens.responses("s1")) == [700, 50_000, 60_000]
    context = usage.context("s1")
    assert context is not None and context.tokens == 700


def test_a_missing_or_unreadable_store_reads_nothing_and_stops_no_round(
    opencode: Store, tokens: TokenStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    opencode.step(pid(T0), opencode.message("msg_1", "ses_a"), "ses_a", T0, inp=10)
    garbage = tmp_path / "garbage.db"
    garbage.write_bytes(b"not a database" * 100)
    missing = Watched("s2", USAGE, f"{tmp_path / 'gone.db'}#ses_a", "ses_a", "OpenCode store")
    unreadable = Watched("s3", USAGE, f"{garbage}#ses_a", "ses_a", "OpenCode store")
    usage = usage_of(tokens, missing, unreadable, watch(opencode))
    with caplog.at_level(logging.WARNING):
        usage.poll()
        usage.poll()
    assert [r.input for r in tokens.responses("s1")] == [10]  # the one that can be read
    assert tokens.responses("s2") == tokens.responses("s3") == []
    assert sum("garbage.db" in r.getMessage() for r in caplog.records) == 1  # said once


def test_the_usage_read_never_touches_the_token_tables(opencode: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    opencode.step(pid(T0), opencode.message("msg_1", "ses_a"), "ses_a", T0, inp=10)
    asked: list[tuple[int, str | None, str | None]] = []
    production = store_db.authorize

    def recording(action: int, first: str | None, second: str | None, db: str | None, trigger: str | None) -> int:
        asked.append((action, first, second))
        return production(action, first, second, db, trigger)

    monkeypatch.setattr(store_db, "authorize", recording)
    batch = store_db.read_usage(opencode.path, "ses_a", (0, ""), 10, count=True)
    assert len(batch.parts) == 1 and batch.size == 1
    tables = {first for action, first, _ in asked if action == sqlite3.SQLITE_READ}
    assert tables == {"part", "message"}
    assert not {t for t, _ in store_db.READABLE} & {"account", "credential", "session_share"}


# --- the runtime -------------------------------------------------------------------------------------------------


def test_opencode_models_are_exact_entries_of_its_catalogue() -> None:
    toml = Path(__file__).parents[1] / "src" / "muxtower" / "runtimes" / "defaults" / "opencode.toml"
    usage = UsageConfig.model_validate(checked_usage(tomllib.loads(toml.read_text())["usage"], "opencode.toml"))
    assert usage.reader == "opencode-store" and usage.context_window is None  # no window guessed
    sonnet = usage.model("anthropic/claude-sonnet-4-5")
    assert sonnet is not None and (sonnet.context_window, sonnet.auto_compact) == (1_000_000, 968_000)
    gpt = usage.model("openai/gpt-5")
    assert gpt is not None and (gpt.context_window, gpt.auto_compact, gpt.cache_write) == (400_000, 252_000, 0)
    assert usage.model("openai/gpt-5.7") is None  # not listed: never another model's numbers
    assert usage.model("anthropic/claude-sonnet-4-5-20270101") is None
    tiered = usage.model("openai/gpt-5.4")
    assert tiered is not None and not tiered.priced  # priced by tiers of context: no one price


def test_a_linked_pane_reads_the_conversation_it_shows_and_those_it_showed(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, server: Server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    data = tmp_path / "data"
    (data / "opencode").mkdir(parents=True)
    Store(data / "opencode" / "opencode.db")
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    (tmp_path / "config" / "runtimes").mkdir(parents=True)
    (tmp_path / "config" / "runtimes" / "linked.toml").write_text(
        'transcript = "opencode-db"\n' + RUNTIME + '\n[usage]\nreader = "opencode-store"\n'
    )
    app = make_app()
    session_id, link = _up(app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"))
    link.on_event(created("ses_b"))  # /new
    link.on_event(status("ses_b", "busy"))
    [watched] = app.state.token_usage.watched()
    db = data / "opencode" / "opencode.db"
    assert (watched.session_id, watched.path, watched.also) == (session_id, f"{db}#ses_b", (f"{db}#ses_a",))
    assert watched.thread == "ses_b"
