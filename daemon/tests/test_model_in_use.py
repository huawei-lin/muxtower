"""`Session.in_use`: the model and effort each agent's log says it works with, against its launch options: a model
picked inside the agent, options changed here, a sleep, a /clear, a switch to another agent, a log read by a release
from before this was kept, and a node's session."""

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.infra.db import Database
from muxtower.nodes.protocol import PROTOCOL
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.models import CreateSession, ReconfigureSession
from muxtower.tokens import service as token_service
from muxtower.tokens.in_use import in_use
from muxtower.tokens.models import ModelInUse
from muxtower.tokens.readers import InUse, split_effort
from muxtower.tokens.service import TokenUsage, Watched
from muxtower.tokens.store import LogRead, TokenStore
from tests.fakes import FakeTmux
from tests.test_interrupt import _link
from tests.test_opencode_usage import MODEL
from tests.test_opencode_usage import Store as OpenCode
from tests.test_tokens import CLAUDE, CODEX, assistant, token_count, watch, write
from tests.test_tokens_api import _hub_and_node

T1, T2, T3 = "2026-12-10T10:00:00Z", "2026-12-10T10:05:00Z", "2026-12-10T10:10:00Z"


def claude(mid: str, at: str, model: str, effort: str | None, **extra: Any) -> str:
    line = json.loads(assistant(mid, at, 10, 100, 0, 5, **extra))
    line["message"]["model"] = model
    return json.dumps(line if effort is None else {**line, "effort": effort, "perTurnEffort": effort})


def turn(at: str, model: str, effort: str | None) -> str:
    return json.dumps({"timestamp": at, "type": "turn_context", "payload": {"model": model, "effort": effort}})


def applied(at: str, model: str, effort: str | None) -> str:
    settings = {"model": model, "reasoning_effort": effort, "cwd": "/w"}
    body = {"type": "thread_settings_applied", "thread_settings": settings}
    return json.dumps({"timestamp": at, "type": "event_msg", "payload": body})


@pytest.fixture
def store(tmp_path: Path) -> TokenStore:
    db = Database(tmp_path / "state.db")
    db.migrate()
    return TokenStore(db)


def said(tokens: TokenUsage, sid: str = "s1") -> tuple[str, str | None] | None:
    seen = tokens.in_use(sid)
    return (seen.model, seen.effort) if seen else None


# --- what each agent's log says -----------------------------------------------------------------------------------


def test_claude_code_says_both_on_each_response_and_a_subagents_is_not_the_sessions(
    tmp_path: Path, store: TokenStore
) -> None:
    log = write(tmp_path / "t.jsonl", claude("a", T1, "claude-sonnet-5-6", "high"))
    tokens = TokenUsage(store, lambda: [watch(log)])
    assert tokens.poll() and said(tokens) == ("claude-sonnet-5-6", "high")
    write(log, claude("b", T2, "claude-opus-5-6", "xhigh"), append=True)  # /model
    assert tokens.poll() and said(tokens) == ("claude-opus-5-6", "xhigh")
    write(log, claude("c", T3, "claude-haiku-5-5", "low", isSidechain=True), append=True)
    write(log, claude("d", T3, "<synthetic>", None), append=True)  # an API error's line
    tokens.poll()
    assert said(tokens) == ("claude-opus-5-6", "xhigh")
    write(log, claude("e", T3, "claude-haiku-4-5", None), append=True)  # no effort: the last model's is not kept
    assert tokens.poll() and said(tokens) == ("claude-haiku-4-5", None)
    assert not tokens.poll()  # nothing new: no news to every device


def test_codex_says_a_change_before_the_next_turn(tmp_path: Path, store: TokenStore) -> None:
    log = write(tmp_path / "r.jsonl", applied(T1, "gpt-6.3-astra", "high"))
    tokens = TokenUsage(store, lambda: [watch(log, CODEX)])
    assert tokens.poll() and said(tokens) == ("gpt-6.3-astra", "high")  # nothing asked yet
    write(log, turn(T2, "gpt-6.3-astra", "high"), token_count(T2, 10, 0, 5, 10), append=True)
    tokens.poll()
    write(log, applied(T3, "gpt-6.1-sol", "low"), append=True)
    assert tokens.poll() and said(tokens) == ("gpt-6.1-sol", "low")
    # The usage counted stays with the model that made it until a turn runs on the other.
    assert store.responses("s1")[-1].model == "gpt-6.3-astra"


def test_antigravity_names_the_effort_in_the_model(
    tmp_path: Path, store: TokenStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from muxtower.agents.agy_files import LOGS, PUBLIC, default_home

    monkeypatch.setenv("HOME", str(tmp_path))
    usage = load_runtimes(None)["antigravity"].config.usage
    assert usage is not None
    folder = default_home().joinpath("brain", "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", *LOGS)
    folder.mkdir(parents=True)

    def step(index: int, at: str, model: str) -> str:
        return json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "step_index": index, "created_at": at,
                           "model": model, "input_tokens": 1, "cache_read_tokens": 1, "output_tokens": 1})  # fmt: skip

    log = write(folder / PUBLIC, step(0, T1, "gemini-4-neon-high"))
    tokens = TokenUsage(store, lambda: [watch(log, usage)])
    assert tokens.poll() and said(tokens) == ("gemini-4-neon", "high")
    write(log, step(1, T2, "claude-opus-5-5-medium"), append=True)
    assert tokens.poll() and said(tokens) == ("claude-opus-5-5", "medium")
    write(log, step(2, T3, "gemini-pro-orchestrator"), append=True)
    assert tokens.poll() and said(tokens) == ("gemini-pro-orchestrator", None)


def test_opencode_says_its_variant(tmp_path: Path, store: TokenStore) -> None:
    usage = load_runtimes(None)["opencode"].config.usage
    assert usage is not None
    opencode = OpenCode(tmp_path / "opencode.db")
    opencode.step("prt_1", opencode.message("msg_1", "ses_a", variant="max"), "ses_a", 1_700_000_000_000, 10)
    locator = opencode.locator("ses_a")
    tokens = TokenUsage(store, lambda: [Watched("s1", usage, locator, "ses_a", "test")])
    assert tokens.poll() and said(tokens) == (MODEL, "max")
    opencode.step("prt_2", opencode.message("msg_2", "ses_a", variant="default"), "ses_a", 1_700_000_001_000, 10)
    assert tokens.poll() and said(tokens) == (MODEL, None)


# --- which log ----------------------------------------------------------------------------------------------------


def test_a_sleeping_session_and_a_new_conversation_keep_what_was_last_said(tmp_path: Path, store: TokenStore) -> None:
    log = write(tmp_path / "t1.jsonl", claude("a", T1, "claude-opus-5-6", "xhigh"))
    watched = [watch(log)]
    tokens = TokenUsage(store, lambda: watched)
    tokens.poll()
    watched[0] = Watched("s1", CLAUDE, None, None, "test")  # asleep: no log known
    assert tokens.poll() and tokens.context("s1") is None  # its context goes, as before
    assert said(tokens) == ("claude-opus-5-6", "xhigh")
    restarted = TokenUsage(store, lambda: watched)
    restarted.poll()
    assert said(restarted) == ("claude-opus-5-6", "xhigh")
    log.unlink()
    watched[0] = watch(write(tmp_path / "t2.jsonl", json.dumps({"type": "user"})))  # /clear
    tokens.poll()
    assert said(tokens) == ("claude-opus-5-6", "xhigh")
    watched.clear()
    tokens.poll()
    assert said(tokens) is None


def test_another_agents_log_says_nothing_of_the_one_it_was_switched_to(tmp_path: Path, store: TokenStore) -> None:
    watched = [watch(write(tmp_path / "t.jsonl", claude("a", T1, "claude-opus-5-6", "xhigh")))]
    tokens = TokenUsage(store, lambda: watched)
    tokens.poll()
    watched[0] = Watched("s1", CODEX, None, None, "test")
    assert tokens.poll() and said(tokens) is None
    watched[0] = watch(write(tmp_path / "r.jsonl", turn(T2, "gpt-6.3-astra", "high")), CODEX)
    tokens.poll()
    assert said(tokens) == ("gpt-6.3-astra", "high")


@pytest.mark.parametrize("asleep", [False, True])
def test_a_log_read_by_an_older_release_is_looked_through_from_its_end_once(
    tmp_path: Path, store: TokenStore, monkeypatch: pytest.MonkeyPatch, asleep: bool
) -> None:
    monkeypatch.setattr(token_service, "TAILS", (400, 10_000))
    big = json.dumps({"type": "user", "message": {"content": "图" * 300}})  # fills the first look, cut inside a line
    log = write(tmp_path / "t.jsonl", claude("a", T1, "claude-sonnet-5-6", "high"),
                claude("b", T2, "claude-opus-5-6", "xhigh"), big)  # fmt: skip
    TokenUsage(store, lambda: [watch(log)]).poll()
    _forget_in_use(store)
    counted = store.responses("s1")
    watched = Watched("s1", CLAUDE, None, None, "test") if asleep else watch(log)
    tokens = TokenUsage(store, lambda: [watched])
    tokens.poll()
    assert said(tokens) == ("claude-opus-5-6", "xhigh") and store.responses("s1") == counted
    log.unlink()  # kept now: never read again
    again = TokenUsage(store, lambda: [Watched("s1", CLAUDE, None, None, "test")])
    again.poll()
    assert said(again) == ("claude-opus-5-6", "xhigh")


def test_an_older_releases_log_that_is_gone_or_another_agents_says_nothing(tmp_path: Path, store: TokenStore) -> None:
    log = write(tmp_path / "t.jsonl", claude("a", T1, "claude-opus-5-6", "xhigh"))
    TokenUsage(store, lambda: [watch(log)]).poll()
    _forget_in_use(store)
    switched = TokenUsage(store, lambda: [Watched("s1", CODEX, None, None, "test")])
    switched.poll()
    assert said(switched) is None
    _forget_in_use(store)
    log.unlink()
    gone = TokenUsage(store, lambda: [Watched("s1", CLAUDE, None, None, "test")])
    gone.poll()
    assert said(gone) is None


def _forget_in_use(store: TokenStore) -> None:
    """The logs' states as the release before kept them."""
    for log in store.logs("s1"):
        state = {k: v for k, v in log.state.items() if k not in ("in_use", "reader")}
        store.save("s1", LogRead(log.path, log.thread, log.file_id, log.offset, state, log.read_at), [])


# --- against the launch options -----------------------------------------------------------------------------------

NOW = datetime(2026, 12, 10, 10, tzinfo=UTC)
BEFORE, AFTER = NOW - timedelta(minutes=1), NOW + timedelta(minutes=1)


@pytest.mark.parametrize(
    ("model", "effort", "chosen_at", "expected"),
    [
        ("sonnet", "low", None, ("claude-opus-5-6", "xhigh")),  # picked inside the agent since
        ("sonnet", "low", BEFORE, ("claude-opus-5-6", "xhigh")),
        ("sonnet", "low", AFTER, ("sonnet", "low")),  # started again with these, nothing answered yet
        ("sonnet", None, AFTER, ("sonnet", None)),  # another model: the last one's effort is not its own
        ("opus", None, AFTER, ("claude-opus-5-6", "xhigh")),  # the same model by its alias
        ("opus[1m]", "low", AFTER, ("claude-opus-5-6", "low")),
        (None, "low", AFTER, ("claude-opus-5-6", "low")),
        (None, None, AFTER, ("claude-opus-5-6", "xhigh")),
    ],
)
def test_the_launch_options_count_only_while_newer_than_the_log(
    model: str | None, effort: str | None, chosen_at: datetime | None, expected: tuple[str, str | None]
) -> None:
    found = in_use(InUse("claude-opus-5-6", "xhigh", NOW), model, effort, chosen_at, False)
    assert found == ModelInUse(model=expected[0], effort=expected[1])


def test_before_any_response_it_is_what_it_was_started_with() -> None:
    assert in_use(None, "opus", "max", NOW, False) == ModelInUse(model="opus", effort="max")
    assert in_use(None, None, "max", NOW, False) is None  # an effort of no known model
    assert in_use(None, "gemini-4-neon-high", None, NOW, True) == ModelInUse(model="gemini-4-neon", effort="high")
    assert in_use(None, "some-model-high", None, NOW, False) == ModelInUse(model="some-model-high", effort=None)


@pytest.mark.parametrize("name", ["", "high", "-high", "gemini", "模型-“high”"])
def test_a_name_without_an_effort_stays_whole(name: str) -> None:
    assert split_effort(name) == (name, None)


# --- in the API ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("runtime", "model", "shown"),
    [
        ("claude-code", "opus", "opus"),
        ("codex", "gpt-6.3-astra", "gpt-6.3-astra"),
        ("antigravity", "gemini-4-neon-high", "gemini-4-neon"),
        ("opencode", "acme/model-1", "acme/model-1"),
    ],
)
def test_options_changed_here_show_at_once_awake_or_asleep(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, runtime: str, model: str,
    shown: str,
) -> None:  # fmt: skip
    created = app.state.sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path), name="t"))

    def get() -> dict[str, str | None] | None:
        said: dict[str, str | None] | None = client.get(f"/v1/sessions/{created.id}", headers=auth).json()["in_use"]
        return said

    assert get() is None  # nothing chosen, nothing said
    # What its log said until now, on another model.
    past = datetime.now(UTC)
    app.state.token_usage.service._in_use[created.id] = InUse("model-0", "low", past)
    assert get() == {"model": "model-0", "effort": "low"}
    app.state.reconfigurer.reconfigure(created.id, ReconfigureSession(model=model, effort="high"))
    assert get() == {"model": shown, "effort": "high"}
    app.state.token_usage.service._in_use[created.id] = InUse("model-9", "max", datetime.now(UTC))  # its next response
    assert get() == {"model": "model-9", "effort": "max"}
    record = app.state.sessions.record(created.id)
    record.sleeping, record.interrupted_at = True, datetime.now(UTC)
    app.state.sessions.repo.upsert(record)
    assert get() == {"model": "model-9", "effort": "max"}
    app.state.reconfigurer.reconfigure(created.id, ReconfigureSession(effort="low"))
    assert get() == {"model": shown, "effort": "low"}


def test_a_nodes_session_says_its_own(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> None:
    hub, api, name = _hub_and_node(make_app, tmux, tmp_path)

    async def run() -> None:
        _link(hub, api, name, [], PROTOCOL)
        [listed] = hub.state.directory.list()
        assert listed.node == name
        assert listed.in_use == ModelInUse(model="claude-opus-5-5", effort=None)  # its made-up log says no effort

    asyncio.run(run())
