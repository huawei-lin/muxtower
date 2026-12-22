"""The slash commands the owner sends, kept on the hub per runtime: counted from the owner's own sends only,
suggested from the second use, the most used first; only the word and a short argument kept; forgotten on
request; a node asks its hub."""

import json
import logging
import stat
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.infra.install_key import InstallKey
from muxtower.sessions.models import CreateSession
from muxtower.slash.models import MAX_ARGUMENT
from muxtower.slash.service import SlashMemory, parse
from muxtower.slash.store import SlashCommandStore


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


def _memory(app: FastAPI) -> SlashMemory:
    return SlashMemory(SlashCommandStore(app.state.slash_memory.store.db), app.state.slash_memory.key, Clock())


def _client(app: FastAPI) -> tuple[TestClient, dict[str, str]]:
    _, token = app.state.tokens.create("phone")
    return TestClient(app), {"Authorization": f"Bearer {token}"}


def _commands(client: TestClient, auth: dict[str, str], runtime: str) -> list[tuple[str, str, int]]:
    got = client.get("/v1/slash-commands", params={"runtime": runtime}, headers=auth)
    assert got.status_code == 200
    return [(c["command"], c["text"], c["uses"]) for c in got.json()["commands"]]


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("/compact", ("compact", "/compact")),
        ("  /model   opus  ", ("model", "/model opus")),
        ("/clear\n", ("clear", "/clear")),
        ("\n\t/compact", ("compact", "/compact")),  # leading line breaks count as nothing (`slash/syntax.py`)
        ("note\n/compact", None),  # a later line is no command
        ("\ufeff\u200b/model opus", ("model", "/model opus")),  # nor do format characters (Cf)
        ("/review " + "x" * MAX_ARGUMENT, ("review", "/review " + "x" * MAX_ARGUMENT)),
        ("/review " + "x" * (MAX_ARGUMENT + 1), ("review", "/review")),  # a longer argument is not kept
        ("/plan first line\nsecond line", ("plan", "/plan")),  # nor one over lines: that is a message
        ("hello /compact", None),
        ("/usr/bin/env", None),  # a path
        ("/", None),
        ("", None),
        ("please /clear", None),
    ],
)  # fmt: skip
def test_only_a_slash_command_is_kept_with_a_short_argument(text: str, kept: tuple[str, str] | None) -> None:
    assert parse(text) == kept


def test_counted_per_runtime_and_suggested_from_the_second_use(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    memory = _memory(app)
    app.state.slash_memory = memory
    client, auth = _client(app)
    assert memory.sent("claude", "/compact")
    assert _commands(client, auth, "claude") == []  # once is not yet a habit
    memory.sent("claude", "/compact")
    memory.sent("claude", "/model sonnet")
    memory.sent("claude", "/model opus")
    memory.sent("claude", "/model opus")  # the same full text twice: offered
    memory.sent("claude", "/review")
    memory.sent("claude", "/review")  # as used as /compact, but later
    memory.sent("codex", "/compact")
    memory.sent("codex", "/compact")
    assert not memory.sent("claude", "fix the build")
    assert _commands(client, auth, "claude") == [
        ("model", "/model opus", 3), ("review", "/review", 2), ("compact", "/compact", 2),
    ]  # fmt: skip
    assert _commands(client, auth, "codex") == [("compact", "/compact", 2)]  # another runtime's own count
    assert _commands(client, auth, "generic") == []


def test_forget_one(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    memory = _memory(app)
    app.state.slash_memory = memory
    client, auth = _client(app)
    for runtime in ("claude", "codex"):
        memory.sent(runtime, "/clear")
        memory.sent(runtime, "/clear")
    assert client.delete("/v1/slash-commands/claude/clear", headers=auth).status_code == 204
    assert _commands(client, auth, "claude") == []
    assert _commands(client, auth, "codex") == [("clear", "/clear", 2)]  # only that runtime's
    assert client.delete("/v1/slash-commands/claude/clear", headers=auth).status_code == 404
    memory.sent("claude", "/clear")
    assert _commands(client, auth, "claude") == []  # counts from nothing again


def test_it_needs_a_device_token(make_app: Callable[..., FastAPI]) -> None:
    client = TestClient(make_app())
    assert client.get("/v1/slash-commands", params={"runtime": "claude"}).status_code == 401
    assert client.delete("/v1/slash-commands/claude/clear").status_code == 401


def test_the_owners_send_is_counted_and_nothing_else_is_kept(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    client, auth = _client(app)
    created = app.state.sessions.create(CreateSession(runtime="claude", cwd="/tmp"))  # noqa: S108
    send = f"/v1/sessions/{created.id}/input"
    for text in ("/model opus", "/model opus", "/compact", "please look at /compact", "/clear"):
        assert client.post(send, json={"text": text, "enter": True}, headers=auth).status_code == 204
    assert client.post(send, json={"text": "/clear", "enter": False}, headers=auth).status_code == 204  # not sent
    assert _commands(client, auth, created.runtime) == [("model", "/model opus", 2)]
    with app.state.slash_memory.store.db.connect() as conn:
        kept = [tuple(r) for r in conn.execute("SELECT command, text FROM slash_commands ORDER BY command")]
    assert kept == [("clear", "/clear"), ("compact", "/compact"), ("model", "/model opus")]  # no other text


def _rows(app: FastAPI) -> list[tuple[str, ...]]:
    with app.state.slash_memory.store.db.connect() as conn:
        return [tuple(r) for r in conn.execute("SELECT * FROM slash_commands")]


def test_an_argument_sent_once_is_never_kept_in_plain(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    memory = _memory(app)
    secret = "/tmp is full, my password is hunter2"  # noqa: S108 - a message, not a path
    memory.sent("claude", secret)
    memory.sent("claude", "/tmp")  # noqa: S108
    rows = _rows(app)
    assert [(r[1], r[3]) for r in rows] == [("tmp", "/tmp")]  # noqa: S108 - offered bare
    assert not [v for r in rows for v in r if isinstance(v, str) and "hunter2" in v]  # its digest only
    assert memory.digest(secret) in rows[0]


def test_a_one_off_argument_does_not_replace_a_frequent_commands_text(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    memory = SlashMemory(app.state.slash_memory.store, app.state.slash_memory.key, Clock())
    app.state.slash_memory = memory
    client, auth = _client(app)
    for _ in range(9):
        memory.sent("claude", "/compact")
    memory.sent("claude", "/compact focus on the billing page, key is 1234")
    assert _commands(client, auth, "claude") == [("compact", "/compact", 10)]
    memory.sent("claude", "/compact focus on the tests")  # another one-off: the candidate moves on
    memory.sent("claude", "/compact focus on the billing page, key is 1234")  # not twice in a row
    assert _commands(client, auth, "claude") == [("compact", "/compact", 12)]


def test_an_argument_sent_twice_becomes_the_text(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    memory = SlashMemory(app.state.slash_memory.store, app.state.slash_memory.key, Clock())
    app.state.slash_memory = memory
    client, auth = _client(app)
    memory.sent("claude", "/model opus")
    memory.sent("claude", "/model")  # a bare word changes nothing
    memory.sent("claude", "/model opus")
    assert _commands(client, auth, "claude") == [("model", "/model opus", 3)]
    memory.sent("claude", "/model")
    assert _commands(client, auth, "claude") == [("model", "/model opus", 4)]  # kept
    memory.sent("claude", "/model sonnet")
    memory.sent("claude", "/model sonnet")
    assert _commands(client, auth, "claude") == [("model", "/model sonnet", 6)]


def test_an_agents_send_is_not_counted(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    client, auth = _client(app)
    created = app.state.sessions.create(CreateSession(runtime="claude", cwd="/tmp"))  # noqa: S108
    call = {"name": "send_message", "arguments": {"session_id": created.id, "text": "/compact"}}
    for i in range(2):
        body = {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": call}
        sent = client.post("/v1/mcp", json=body, headers=auth).json()
        assert sent["result"]["content"][0]["text"].startswith("Typed into")
    with app.state.slash_memory.store.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM slash_commands").fetchone()[0] == 0


async def test_the_hub_answers_a_node(make_app: Callable[..., FastAPI]) -> None:
    from muxtower.nodes import asked

    app = make_app()
    memory = app.state.slash_memory

    async def ask(i: int, params: dict[str, object]) -> dict[str, object]:
        frame = {"id": i, "method": "slash_commands", "params": params}
        reply: dict[str, object] = json.loads(await asked.answer(app.state.mcp, "mac", frame, slash=memory))
        return reply

    for i in range(2):
        assert (await ask(i, {"op": "record", "runtime": "codex", "text": "/status"}))["result"] == {"recorded": True}
    listed = (await ask(3, {"op": "list", "runtime": "codex"}))["result"]
    assert isinstance(listed, dict) and [c["text"] for c in listed["commands"]] == ["/status"]
    assert (await ask(4, {"op": "forget", "runtime": "codex", "command": "status"}))["result"] == {"forgotten": True}
    assert (await ask(5, {"op": "list", "runtime": "codex"}))["result"] == {"commands": []}


def test_a_candidate_is_keyed_by_the_hub_and_its_key_kept_private(tmp_path: Path) -> None:
    store = SlashCommandStore.__new__(SlashCommandStore)  # no table needed: digests only
    path = tmp_path / "state" / "slash_command_key"
    first = SlashMemory(store, InstallKey(path, "the key"))
    full = "/model opus"
    assert first.digest(full) == first.digest(full)  # a repeat matches under the same key
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert len(path.read_text()) == 64 and full not in path.read_text()
    again = SlashMemory(store, InstallKey(path, "the key"))  # the hub started again: the same key
    assert again.digest(full) == first.digest(full)
    other = SlashMemory(store, InstallKey(tmp_path / "other" / "slash_command_key", "the key"))
    assert other.digest(full) != first.digest(full)  # another key, another digest
    path.write_text("not a key")
    remade = SlashMemory(store, InstallKey(path, "the key"))  # unreadable: a new key, old candidates never match
    assert remade.digest(full) != first.digest(full)
    assert len(bytes.fromhex(path.read_text())) == 32 and stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not [p for p in path.parent.iterdir() if p.name.startswith(".")]  # nothing left half-written


def test_a_key_of_the_wrong_length_is_said_and_replaced(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "slash_command_key"
    for wrong in ("ab" * 16, "zz" * 32):  # 16 bytes; not hex
        path.write_text(wrong)
        with caplog.at_level(logging.WARNING, logger="muxtower.slash"):
            key = InstallKey(path, "the key")()
        assert len(key) == 32 and path.read_text() == key.hex()
        assert any("unreadable: making a new one" in r.getMessage() for r in caplog.records)
        assert not any(key.hex() in r.getMessage() or wrong in r.getMessage() for r in caplog.records)
        caplog.clear()


def test_a_key_not_written_leaves_no_copy_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("muxtower.infra.install_key.os.replace", fail)
    with pytest.raises(OSError, match="disk full"):
        InstallKey(tmp_path / "slash_command_key", "the key")()
    assert list(tmp_path.iterdir()) == []
