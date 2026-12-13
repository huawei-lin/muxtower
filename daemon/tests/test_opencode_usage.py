"""OpenCode's token usage (`opencode-store`, tokens/readers.py) from a made-up store: OpenCode's schema, made-up
rows, dummy token tables. Each model call's step once across rounds and a restart, its context the call's total,
a compaction's summary call no context, an automatic compaction observed; the cursor in the order parts were
written (one millisecond, an id that wrapped); a /new keeps what was counted; a store missing or unreadable reads
nothing; the token tables never read; the runtime's models exact, from OpenCode's catalogue."""

import json
import logging
import os
import sqlite3
import time
import tomllib
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI

import muxtower
from muxtower.errors import NotFound
from muxtower.infra.db import Database, statements
from muxtower.sources.opencode import store_db
from muxtower.tokens import service as token_service
from muxtower.tokens.models import ThresholdSource
from muxtower.tokens.readers import OpenCodeStoreReader, Response
from muxtower.tokens.service import TokenUsage, Watched
from muxtower.tokens.spec import UsageConfig, checked_usage
from muxtower.tokens.store import LogRead, TokenStore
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
             out: int = 0, reasoning: int = 0, cost: Any = 0.5) -> None:  # fmt: skip
        tokens = {"input": inp, "output": out, "reasoning": reasoning, "cache": {"read": read, "write": write}}
        self.part(part, mid, session, at, {"type": "step-finish", "reason": "stop", "cost": cost, "tokens": tokens})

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


# --- follow-ups: the agent's ids apart from Remote Control's, an idle pane asks nothing, the measure ------------


def _linked_app(
    make_app: Callable[..., FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, label: str = ""
) -> FastAPI:
    data = tmp_path / "data"
    (data / "opencode").mkdir(parents=True)
    Store(data / "opencode" / "opencode.db")
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    (tmp_path / "config" / "runtimes").mkdir(parents=True)
    (tmp_path / "config" / "runtimes" / "linked.toml").write_text(
        label + 'transcript = "opencode-db"\n' + RUNTIME + '\n[usage]\nreader = "opencode-store"\n' + USAGE_TOML
    )
    return make_app()


def test_a_linked_panes_conversations_are_never_remote_control_ids(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, server: Server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    app = _linked_app(make_app, tmp_path, monkeypatch)
    session_id, link = _up(app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"))
    link.on_event(created("ses_b"))  # /new
    link.on_event(status("ses_b", "busy"))
    directory, repo = app.state.directory, app.state.sessions.repo
    assert [s.remote_id for s in directory.list() if s.id == session_id] == ["ses_b"]  # listed: bridges noted
    assert repo.remote_ids() == {}  # what bridges, former bridges and routing by id read: no ses_
    with pytest.raises(NotFound):
        directory.get("ses_a")  # never routed to the pane as a Remote Control id would be
    assert repo.agent_ids_of(session_id) == ["ses_a", "ses_b"]


def test_a_pane_linked_before_its_ids_were_kept_keeps_its_old_one_after_a_new(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, server: Server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    app = _linked_app(make_app, tmp_path, monkeypatch)
    session_id, link = _up(app, tmux, tmp_path)
    repo = app.state.sessions.repo
    record = repo.get(session_id)
    record.agent_id = "ses_old"  # what an earlier release kept: its agent id, and no row of it
    repo.upsert(record)
    link.on_event(created("ses_new"))
    link.on_event(status("ses_new", "busy"))
    assert set(repo.agent_ids_of(session_id)) == {"ses_new", "ses_old"}
    [watched] = app.state.token_usage.watched()
    db = tmp_path / "data" / "opencode" / "opencode.db"
    assert (watched.path, watched.also) == (f"{db}#ses_new", (f"{db}#ses_old",))


def test_the_migration_moves_a_linked_panes_ids_out_of_the_remote_control_table(tmp_path: Path) -> None:
    db = Database(tmp_path / "state.db")
    db.migrate()
    with db.connect() as conn:  # as it was before 055, with what the list noted then
        conn.execute("DELETE FROM schema_migrations WHERE version = '055_session_agent_ids'")
        conn.execute("DROP TABLE session_agent_ids")
        conn.execute(
            "INSERT INTO sessions (id, name, runtime, cwd, source, socket, tmux_session, pane_id, created_at, "
            "agent_id) VALUES ('pane', 'Plan the launch', 'opencode', '/srv', 'launched', 's', 't', '%1', 'x', "
            "'ses_now')"
        )
        bridge = json.dumps({"capabilities": {"remote_control": True}})
        thread = json.dumps({"capabilities": {"remote_control": False}})
        conn.executemany(
            "INSERT INTO archived_sessions (session_id, remote_id, session, archived_at) VALUES (?, ?, ?, 'x')",
            [("gone", "ses_gone", thread), ("rc-pane", "session_rc", bridge)],
        )
        conn.executemany(
            "INSERT INTO session_remote_ids (remote_id, session_id, seen_at) VALUES (?, ?, 'x')",
            [("ses_now", "pane"), ("ses_gone", "gone"), ("session_rc", "rc-pane"), ("session_live", "pane")],
        )
    db.migrate()
    with db.connect() as conn:
        remote = {r["remote_id"] for r in conn.execute("SELECT remote_id FROM session_remote_ids")}
        agents = {r["agent_id"]: r["session_id"] for r in conn.execute("SELECT * FROM session_agent_ids")}
    assert remote == {"session_rc", "session_live"}  # Remote Control's stay
    assert agents == {"ses_now": "pane", "ses_gone": "gone"}


def _counting(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    asked: list[str] = []
    real = store_db.read_usage

    def counted(db: Path, session_id: str, *args: Any, **kwargs: Any) -> store_db.UsageBatch:
        asked.append(session_id)
        return real(db, session_id, *args, **kwargs)

    monkeypatch.setattr(store_db, "read_usage", counted)
    return asked


def _settled(opencode: Store) -> None:
    """The store's files as if last written 10 s ago: past the racy second, a stamp of them is trusted."""
    at = time.time_ns() - 10_000_000_000
    for file in (opencode.path, Path(f"{opencode.path}-wal")):
        if file.exists():
            os.utime(file, ns=(at, at))


def test_an_idle_pane_asks_its_store_nothing_its_old_conversations_neither(
    opencode: Store, tokens: TokenStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    opencode.step(pid(T0), opencode.message("msg_1", "ses_a"), "ses_a", T0, inp=10)
    opencode.step(pid(T0 + 1), opencode.message("msg_2", "ses_b"), "ses_b", T0 + 1, inp=20)
    _settled(opencode)
    asked = _counting(monkeypatch)
    usage = usage_of(tokens, watch(opencode, "ses_b", "ses_a"))  # after a /new: ses_a is `also`
    usage.poll()  # read to their ends
    assert sorted(asked) == ["ses_a", "ses_b"]
    asked.clear()
    for _ in range(3):
        usage.poll()
    assert asked == []  # caught up, and the store's files as they were: no query, no scan
    opencode.step(pid(T0 + 2), opencode.message("msg_3", "ses_b"), "ses_b", T0 + 2, inp=30)  # a write
    _settled(opencode)
    usage.poll()
    assert sorted(asked) == ["ses_a", "ses_b"]  # the files changed: each asked once
    asked.clear()
    usage.poll()
    assert asked == []
    assert sorted(r.input for r in tokens.responses("s1")) == [10, 20, 30]


def test_a_write_in_the_tick_of_the_last_read_is_still_read_next_round(
    opencode: Store, tokens: TokenStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def checkpointed() -> None:  # the log emptied into the database: an empty -wal is as none
        db = sqlite3.connect(opencode.path)
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.close()

    room = sqlite3.connect(opencode.path)  # free pages, so the next write leaves the database's size as it is
    room.execute("CREATE TABLE room (b BLOB)")
    room.execute("INSERT INTO room VALUES (zeroblob(65536))")
    room.commit()
    room.execute("DELETE FROM room")
    room.commit()
    room.close()
    opencode.step(pid(T0), opencode.message("msg_1", "ses_a"), "ses_a", T0, inp=10)
    checkpointed()
    asked = _counting(monkeypatch)
    usage = usage_of(tokens, watch(opencode, "ses_a"))
    usage.poll()  # read just after the write: its stamp is racy
    seen = opencode.path.stat()
    opencode.step(pid(T0 + 1), opencode.message("msg_2", "ses_a"), "ses_a", T0 + 1, inp=20)  # within that tick
    checkpointed()
    os.utime(opencode.path, ns=(seen.st_atime_ns, seen.st_mtime_ns))
    now = opencode.path.stat()
    assert (now.st_mtime_ns, now.st_size) == (seen.st_mtime_ns, seen.st_size)  # the files say nothing changed
    usage.poll()
    assert asked == ["ses_a", "ses_a"]  # asked again all the same
    assert sorted(r.input for r in tokens.responses("s1")) == [10, 20]
    _settled(opencode)
    asked.clear()
    usage.poll()  # settled: read once more, to a trusted stamp
    usage.poll()
    assert asked == ["ses_a"]


def test_the_context_is_the_sum_of_a_step_shaped_as_anthropics() -> None:
    # A step-finish as OpenCode 1.18.30 writes one for an anthropic model (its keys; every value made up): the
    # provider's `total` is input with its caches plus output, and the sum of the parts is that.
    step = {
        "type": "step-finish", "reason": "tool-calls", "snapshot": "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
        "cost": 0.0213, "tokens": {"total": 43_312, "input": 12, "output": 800, "reasoning": 0,
                                   "cache": {"read": 41_000, "write": 1_500}},
        "id": pid(T0), "messageID": "msg_1", "sessionID": "ses_a",
    }  # fmt: skip
    message = {"role": "assistant", "providerID": "anthropic", "modelID": "claude-sonnet-4-5", "summary": False}
    reader = OpenCodeStoreReader()
    response = reader.feed_part(store_db.UsagePart(pid(T0), T0, step, message))
    assert response is not None and response.model == "anthropic/claude-sonnet-4-5"
    reading = reader.reading()
    assert reading is not None and reading.tokens == 43_312 == step["tokens"]["total"]  # type: ignore[index]
    # A provider's `total` that says otherwise is not read: the sum is.
    other = {**step, "tokens": {**step["tokens"], "total": 1}}  # type: ignore[dict-item]
    reader.feed_part(store_db.UsagePart(pid(T0 + 1), T0 + 1, other, message))
    again = reader.reading()
    assert again is not None and again.tokens == 43_312


# --- its own cost: OpenCode's figure first, the estimate for the rest ----------------------------------------------

USAGE_TOML = """[[usage.models]]
match = "acme/model-1"
exact = true
context_window = 200000
input = 3.0
output = 15.0
cache_read = 0.3
cache_write = 3.75
"""


@pytest.mark.parametrize(
    ("said", "kept"),
    [(0.0213, 0.0213), (2, 2.0), (0, None), (0.0, None), (-1.5, None), (None, None), ("0.4", None), (True, None),
     (float("nan"), None), (float("inf"), None)],
)  # fmt: skip
def test_a_steps_own_cost_is_kept_and_its_zero_is_none(said: Any, kept: float | None) -> None:
    step = {"type": "step-finish", "cost": said, "tokens": {"input": 10, "output": 1, "cache": {}}}
    if said is None:
        del step["cost"]
    message = {"role": "assistant", "providerID": "acme", "modelID": "model-1"}
    response = OpenCodeStoreReader().feed_part(store_db.UsagePart(pid(T0), T0, step, message))
    assert response is not None and response.cost == kept


def test_the_totals_show_what_opencode_recorded_and_estimate_only_the_rest(opencode: Store, tokens: TokenStore) -> None:
    m = opencode.message("msg_1", "ses_a")
    opencode.step(pid(T0), m, "ses_a", T0, inp=1_000_000, cost=1.25)  # recorded: its own figure, not the estimate's 1.0
    opencode.step(pid(T0 + 1), m, "ses_a", T0 + 1, inp=1_000_000, cost=0)  # a subscription's 0: the estimate
    free = opencode.message("msg_2", "ses_a", model="acme/model-2")  # no price listed
    opencode.step(pid(T0 + 2), free, "ses_a", T0 + 2, inp=1_000_000, cost=0.75)  # recorded all the same
    opencode.step(pid(T0 + 3), free, "ses_a", T0 + 3, inp=1_000_000, cost=0)  # in neither figure
    watched = watch(opencode)
    usage = usage_of(tokens, watched)
    usage.poll()
    usage_of(tokens, watched).poll()  # read again: each response, its cost, once
    lifetime = usage.detail(watched, ZoneInfo("UTC"), "UTC").lifetime
    assert (lifetime.responses, lifetime.recorded, lifetime.recorded_cost_usd) == (4, 2, 2.0)
    assert (lifetime.estimated_cost_usd, lifetime.unestimated) == (1.0, 1)  # at $1 per million input
    assert (lifetime.cost_usd, lifetime.unpriced) == (2.0, 2)  # the estimate of every priced one, as before


def _as_057_finds_it(tokens: TokenStore) -> None:
    """The state database as 057 finds it, of what was read before it: no cost kept, then its own UPDATE."""
    with tokens.db.connect() as conn:
        conn.execute("UPDATE token_responses SET cost = NULL")
        for statement in statements(MIGRATION_057.read_text()):
            if "ADD COLUMN" not in statement:  # the column is there: the rest of it, as it runs
                conn.execute(statement)


MIGRATION_057 = Path(muxtower.__file__).parent / "infra" / "migrations" / "057_token_cost.sql"


def _compacted_then_new(opencode: Store) -> None:
    """ses_a: an earlier compaction at 160k (its call past the later point); a call at 156k, an automatic
    compaction, its summary, a call after; then a /new: ses_b."""
    first = opencode.message("msg_0", "ses_a")
    opencode.step(pid(T0 - 10), first, "ses_a", T0 - 10, inp=160_000, cost=0.1)
    opencode.part(pid(T0 - 9), opencode.message("msg_0c", "ses_a", model=None), "ses_a", T0 - 9,
                  {"type": "compaction", "auto": True})  # fmt: skip
    opencode.step(pid(T0 - 8), first, "ses_a", T0 - 8, inp=8000, cost=0.1)
    m = opencode.message("msg_1", "ses_a")
    opencode.step(pid(T0), m, "ses_a", T0, inp=5000, read=150_000, out=1000, cost=0.4)
    opencode.part(pid(T0 + 1), opencode.message("msg_2", "ses_a", model=None), "ses_a", T0 + 1,
                  {"type": "compaction", "auto": True})  # fmt: skip
    opencode.step(pid(T0 + 2), opencode.message("msg_3", "ses_a", summary=True), "ses_a", T0 + 2, inp=170_000,
                  cost=0.3)  # fmt: skip
    opencode.step(pid(T0 + 3), opencode.message("msg_4", "ses_a"), "ses_a", T0 + 3, inp=9000, out=100, cost=0.02)
    opencode.step(pid(T0 + 4), opencode.message("msg_5", "ses_b"), "ses_b", T0 + 4, inp=12_000, cost=0.05)


def test_an_archived_sessions_usage_is_the_same_after_057(opencode: Store, tokens: TokenStore) -> None:
    _compacted_then_new(opencode)
    usage_of(tokens, watch(opencode, "ses_b", "ses_a")).poll()
    archived = Watched("s1", USAGE, None, None, "OpenCode store")  # no longer watched: never read again
    with tokens.db.connect() as conn:
        conn.execute("UPDATE token_responses SET cost = NULL")  # as it was counted before 057
    before = usage_of(tokens).detail(archived, ZoneInfo("UTC"), "UTC")
    _as_057_finds_it(tokens)
    after = usage_of(tokens).detail(archived, ZoneInfo("UTC"), "UTC")  # a restart, after the migration
    assert after == before
    assert (after.thread.responses, after.coverage.logs) == (5, 2)  # its conversation (read last) and logs, kept


def test_a_live_session_gets_its_costs_on_the_read_again_its_counts_and_threshold_as_they_were(
    opencode: Store, tokens: TokenStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _compacted_then_new(opencode)
    watched = watch(opencode, "ses_b", "ses_a")
    usage = usage_of(tokens, watched)
    for _ in range(3):
        usage.poll()
    context = usage.context("s1")
    assert context is not None
    assert (context.tokens, context.threshold, context.threshold_source) == (12_000, 156_000, ThresholdSource.OBSERVED)
    counted = [(r.at, r.input, r.cache_read, r.output) for r in tokens.responses("s1")]
    kept = {log.path: (OpenCodeStoreReader(log.state).observed(), OpenCodeStoreReader(log.state).peaks())
            for log in tokens.logs("s1")}  # fmt: skip
    _as_057_finds_it(tokens)
    monkeypatch.setattr(token_service, "STORE_BATCH", 1)  # caught up one part a round: each step of it seen
    again = usage_of(tokens, watched)  # the restart the migration came with
    for _ in range(15):
        again.poll()
        now = again.context("s1")  # none while its own conversation is history again, never a fallback
        assert now is None or (now.threshold, now.threshold_source) == (156_000, ThresholdSource.OBSERVED)
        for log in tokens.logs("s1"):  # read again into the state it kept: nothing kept changes
            reader = OpenCodeStoreReader(log.state)
            assert (reader.observed(), reader.peaks()) == kept[log.path]
    assert again.context("s1") == context
    assert [(r.at, r.input, r.cache_read, r.output) for r in tokens.responses("s1")] == counted  # each once
    lifetime = again.detail(watched, ZoneInfo("UTC"), "UTC").lifetime
    assert (lifetime.responses, lifetime.recorded, lifetime.recorded_cost_usd) == (6, 6, 0.97)


def test_a_cost_once_kept_stays_when_a_read_brings_none(tokens: TokenStore) -> None:
    at = datetime(2026, 1, 1, tzinfo=UTC)
    log = LogRead("db#ses_a", "ses_a", "1:2", 1, {}, at)
    tokens.save("s1", log, [Response(pid(T0), at, MODEL, 7, 0, 0, 1, cost=0.02)])
    tokens.save("s1", log, [Response(pid(T0), at, MODEL, 7, 0, 0, 1)])  # read once more without one
    assert [(r.input, r.cost) for r in tokens.responses("s1")] == [(7, 0.02)]
    assert [r.cost for r in tokens.responses("s1", "ses_a")] == [0.02]


def test_an_opencode_sessions_usage_names_whose_figure_it_is(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, server: Server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    app = _linked_app(make_app, tmp_path, monkeypatch, label='label = "OpenCode"\n')
    session_id, _ = _up(app, tmux, tmp_path, created("ses_a"), status("ses_a", "busy"))
    store = Store.__new__(Store)
    store.path = tmp_path / "data" / "opencode" / "opencode.db"
    store.step(pid(T0), store.message("msg_1", "ses_a"), "ses_a", T0, inp=1_000_000, cost=1.25)
    app.state.token_usage.service.poll()
    found = app.state.directory.token_usage(session_id, "UTC")
    assert (found.recorded_by, found.lifetime.recorded_cost_usd, found.lifetime.estimated_cost_usd) == (
        "OpenCode", 1.25, None,
    )  # fmt: skip
