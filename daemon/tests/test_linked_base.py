"""Linked servers, the base (plan commit 11): `[server]` in a runtime TOML, the protocol registry, OpenCode's
client (Basic auth, SSE, heartbeat timeout), link files, the listener-owner check and `ServerLink`. Everything is
faked: no OpenCode is started, no socket is opened but the client's own in-memory transport."""

import base64
import logging
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict, NotFound, Unavailable
from muxtower.infra import listeners
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.link_files import LinkFiles
from muxtower.sessions.models import CreateSession
from muxtower.sources.linked import LINKED_PROTOCOLS, LinkedProtocol
from muxtower.sources.opencode import client as oc
from muxtower.sources.opencode.actions import OpenCodeActions
from muxtower.sources.opencode.link import LinkState, ServerLink
from muxtower.sources.opencode.ports import Event, ServerPort
from muxtower.sources.opencode.state import OpenCodeTracker
from tests.fakes import FakeTmux

PASSWORD = "pw-" + "x" * 40  # what must never show in a log line, a repr or an error
SERVER = (
    '[server]\nprotocol = "opencode"\nargs = ["--port", "0", "--hostname", "127.0.0.1"]\n'
    'password_env = "AGENT_PASSWORD"\nusername = "u"\n'
)


# --- [server] in a runtime TOML ---------------------------------------------------------------------------------


def _runtime(tmp_path: Path, server: str) -> Any:
    (tmp_path / "linked.toml").write_text(f'name = "linked"\nbinary = "agent"\n{server}')
    return load_runtimes(tmp_path)["linked"].config


def test_a_server_entry_is_read(tmp_path: Path) -> None:
    server = _runtime(tmp_path, SERVER).server
    assert (server.protocol, server.args, server.password_env, server.username) == (
        "opencode", ["--port", "0", "--hostname", "127.0.0.1"], "AGENT_PASSWORD", "u",
    )  # fmt: skip
    assert server.protocol in LINKED_PROTOCOLS


def test_only_opencode_links_of_the_shipped_runtimes() -> None:
    """The enabling commit: OpenCode's TOML declares `[server]`; Claude Code and Codex link to nothing."""
    linked = {name for name, runtime in load_runtimes(None).items() if runtime.config.server is not None}
    assert linked == {"opencode"}


def test_an_unknown_protocol_is_dropped_and_the_runtime_kept(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    config = _runtime(tmp_path, SERVER.replace('"opencode"', '"nope"'))
    assert config.server is None
    assert config.binary == "agent"
    assert "ignoring [server] in runtime file linked.toml: no such protocol" in caplog.text


@pytest.mark.parametrize(
    "server",
    [
        '[server]\nprotocol = "opencode"\nusername = "u"\n',  # no password_env
        SERVER.replace('"AGENT_PASSWORD"', '"not a name"'),
        SERVER.replace('username = "u"', 'username = ""'),
        'server = "opencode"\n',
    ],
)
def test_a_bad_server_entry_is_dropped_and_the_runtime_kept(
    tmp_path: Path, server: str, caplog: pytest.LogCaptureFixture
) -> None:
    config = _runtime(tmp_path, server)
    assert config.server is None
    assert config.binary == "agent"
    assert "ignoring [server] in runtime file linked.toml: its panes run unlinked" in caplog.text


# --- the client ------------------------------------------------------------------------------------------------


def _client(handler: Any) -> oc.OpenCodeClient:
    return oc.OpenCodeClient(4321, "u", PASSWORD, transport=httpx.MockTransport(handler))


def test_requests_carry_basic_auth_to_loopback_only() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"healthy": True})

    assert _client(handler).request("GET", "/global/health") == {"healthy": True}
    assert str(seen[0].url) == "http://127.0.0.1:4321/global/health"
    assert seen[0].headers["authorization"] == "Basic " + base64.b64encode(f"u:{PASSWORD}".encode()).decode()


def test_an_empty_answer_is_none() -> None:
    assert _client(lambda _: httpx.Response(204)).request("POST", "/session/s/prompt_async", {"parts": []}) is None


@pytest.mark.parametrize(
    ("status", "error", "text"),
    [
        (401, Unavailable, oc.REFUSED_LOGIN),
        (403, Unavailable, oc.REFUSED_LOGIN),
        (404, NotFound, oc.MISSING),
        (400, Conflict, oc.REFUSED),
        (500, Unavailable, oc.FAILED),
    ],
)
def test_errors_have_fixed_texts(status: int, error: type[Exception], text: str) -> None:
    client = _client(lambda _: httpx.Response(status, text=f"server said {PASSWORD}"))
    with pytest.raises(error) as raised:
        client.request("GET", "/x")
    assert str(raised.value) == text


def test_unreachable_timed_out_and_garbled() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    for handler, text in (
        (refuse, oc.UNREACHABLE),
        (slow, oc.TIMED_OUT),
        (lambda _: httpx.Response(200, text="{"), oc.GARBLED),
    ):
        with pytest.raises(Unavailable, match=text):
            _client(handler).request("GET", "/x")


def test_the_event_stream_is_unwrapped_and_its_sync_copies_dropped() -> None:
    body = (
        ": a comment\n\n"
        'data: {"directory":"/w","payload":{"type":"server.connected","properties":{}}}\n\n'
        'data: {"directory":"/w","payload":{"type":"sync","properties":{"x":1}}}\n\n'
        'data: {"directory":"/w","payload":\n'
        'data: {"type":"session.status","properties":{"sessionID":"ses_1","status":{"type":"busy"}}}}\n\n'
        "data: not json\n\n"
        'data: {"type":"session.idle","properties":{"sessionID":"ses_1"}}'  # bare, and not ended by a blank line
    )
    client = _client(lambda _: httpx.Response(200, text=body, headers={"content-type": "text/event-stream"}))
    with client.events() as events:
        found = list(events)
    assert found == [
        Event("server.connected", {}, "/w"),
        Event("session.status", {"sessionID": "ses_1", "status": {"type": "busy"}}, "/w"),
        Event("session.idle", {"sessionID": "ses_1"}, None),
    ]


def test_a_silent_stream_is_down_with_its_own_text() -> None:
    def silent(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("no heartbeat", request=request)

    with pytest.raises(Unavailable, match=oc.SILENT), _client(silent).events() as events:
        list(events)


def test_the_stream_waits_three_heartbeats() -> None:
    assert oc.EVENT_TIMEOUT == 30.0  # OpenCode sends server.heartbeat every 10 s


def test_no_password_in_logs_or_repr(caplog: pytest.LogCaptureFixture) -> None:
    logging.getLogger("httpx").setLevel(logging.DEBUG)
    logging.getLogger("httpcore").setLevel(logging.DEBUG)
    caplog.set_level(logging.DEBUG)
    client = _client(lambda _: httpx.Response(401))
    assert logging.getLogger("httpx").level == logging.WARNING  # pinned when a client is made
    assert logging.getLogger("httpcore").level == logging.WARNING
    with pytest.raises(Unavailable) as raised:
        client.request("GET", "/global/health")
    shown = caplog.text + repr(client) + str(raised.value) + repr(raised.value)
    assert PASSWORD not in shown
    assert base64.b64encode(f"u:{PASSWORD}".encode()).decode() not in shown


# --- link files ------------------------------------------------------------------------------------------------


def test_link_files_are_private_and_read_back(tmp_path: Path) -> None:
    files = LinkFiles(tmp_path / "links")
    files.save("s1", 4096, PASSWORD)
    assert (tmp_path / "links").stat().st_mode & 0o777 == 0o700
    assert (tmp_path / "links" / "s1.json").stat().st_mode & 0o777 == 0o600
    found = files.load("s1")
    assert found is not None
    assert (found.port, found.password) == (4096, PASSWORD)
    assert PASSWORD not in repr(found)
    files.save("s1", 4097, "other")
    assert files.load("s1") == type(found)(4097, "other")
    assert [p.name for p in (tmp_path / "links").iterdir()] == ["s1.json"]  # no temporary left


def test_an_untrusted_link_file_is_none(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    files = LinkFiles(tmp_path)
    files.save("loose", 4096, PASSWORD)
    os.chmod(tmp_path / "loose.json", 0o644)
    (tmp_path / "bad.json").write_text('{"port": "x", "password": "p"}')
    os.chmod(tmp_path / "bad.json", 0o600)
    (tmp_path / "link.json").symlink_to(tmp_path / "bad.json")
    assert files.load("loose") is None
    assert files.load("bad") is None
    assert files.load("link") is None
    assert files.load("missing") is None
    assert files.load("../escape") is None
    assert PASSWORD not in caplog.text


def test_the_sweep_leaves_what_is_not_a_regular_file(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    files = LinkFiles(tmp_path / "links")
    files.save("gone", 4096, PASSWORD)
    (tmp_path / "links" / "x.json").mkdir()
    target = tmp_path / "elsewhere.json"
    target.write_text("{}")
    (tmp_path / "links" / "y.json").symlink_to(target)
    os.mkfifo(tmp_path / "links" / "z.json")
    assert files.sweep(set()) == 1
    assert sorted(p.name for p in (tmp_path / "links").iterdir()) == ["x.json", "y.json", "z.json"]
    assert target.exists()  # never followed
    assert "left x.json in the links folder: not a regular file" in caplog.text


def test_a_fifo_link_file_does_not_block(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / "s1.json", 0o600)
    assert LinkFiles(tmp_path).load("s1") is None  # opened without waiting for a writer, then refused


def test_the_sweep_keeps_live_and_interrupted_sessions(tmp_path: Path) -> None:
    files = LinkFiles(tmp_path)
    for session in ("live", "interrupted", "gone"):
        files.save(session, 4096, PASSWORD)
    (tmp_path / ".half.0000.tmp").write_text("{}")
    assert files.sweep({"live", "interrupted"}) == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["interrupted.json", "live.json"]
    files.remove("live")
    assert files.load("live") is None


def test_forgetting_a_session_removes_its_link_file_and_the_sweep_keeps_the_rest(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    sessions = app.state.sessions
    made = sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="Plan the launch"))
    sessions.link_files.save(made.id, 4096, PASSWORD)
    sessions.link_files.save("gone", 4097, PASSWORD)
    sessions.sweep_leftovers()
    assert sessions.link_files.load("gone") is None
    assert sessions.link_files.load(made.id) is not None
    sessions.forget(made.id)
    assert sessions.link_files.load(made.id) is None


# --- the listener-owner check ----------------------------------------------------------------------------------


def _proc(tmp_path: Path, holders: dict[int, list[int]], tcp: list[tuple[str, int, str, int]]) -> Path:
    """A fake /proc: `holders` pid → socket inodes it holds; `tcp` (address, port, state, inode) rows; pid 100's
    child is 101 (and its child 102)."""
    proc = tmp_path / "proc"
    (proc / "net").mkdir(parents=True)
    rows = ["  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode"]
    for i, (address, port, state, inode) in enumerate(tcp):
        rows.append(f"   {i}: {address}:{port:04X} 00000000:0000 {state} 0:0 00:0 0 1000 0 {inode} 1 0")
    (proc / "net" / "tcp").write_text("\n".join(rows) + "\n")
    children = {100: [101], 101: [102]}
    for pid in {100, 101, 102, *holders}:
        (proc / str(pid) / "fd").mkdir(parents=True)
        (proc / str(pid) / "task" / str(pid)).mkdir(parents=True)
        (proc / str(pid) / "task" / str(pid) / "children").write_text(" ".join(map(str, children.get(pid, []))))
        for n, inode in enumerate(holders.get(pid, [])):
            (proc / str(pid) / "fd" / str(n)).symlink_to(f"socket:[{inode}]")
    return proc


LOOP = listeners.LOOPBACK


def test_the_pane_s_listener_is_found_and_another_s_is_not(tmp_path: Path) -> None:
    proc = _proc(
        tmp_path,
        {102: [11], 999: [22]},
        [(LOOP, 4096, "0A", 11), (LOOP, 5000, "0A", 22), ("00000000", 6000, "0A", 11), (LOOP, 7000, "01", 11)],
    )
    assert listeners.family_ports(listeners.pane_family(100, proc), proc) == {4096}
    assert listeners.owns(4096, 100, proc)
    assert not listeners.owns(5000, 100, proc)  # another process's listener: never sent credentials
    assert not listeners.owns(6000, 100, proc)  # not on 127.0.0.1
    assert listeners.wait_for_listener(100, proc=proc, timeout=0) == 4096


def test_no_listener_in_time_or_a_guess_is_none(tmp_path: Path) -> None:
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    none = _proc(tmp_path / "a", {}, [])
    assert listeners.wait_for_listener(100, proc=none, timeout=15, clock=lambda: now[0], sleep=sleep) is None
    assert now[0] >= 15
    two = _proc(tmp_path / "b", {101: [11, 12]}, [(LOOP, 4096, "0A", 11), (LOOP, 4097, "0A", 12)])
    assert listeners.wait_for_listener(100, proc=two, timeout=0) is None
    own = _proc(tmp_path / "c", {101: [11]}, [(LOOP, 8000, "0A", 11)])
    assert listeners.wait_for_listener(100, refused={8000}, proc=own, timeout=0) is None


# --- ServerLink ------------------------------------------------------------------------------------------------


class FakeServer:
    """One OpenCode server, as `ServerPort`s see it: each connect pops the next script of events; an exception in
    a script is raised there (a drop)."""

    def __init__(self, *scripts: list[Event | Exception]) -> None:
        self.scripts = list(scripts)
        self.made: list[tuple[int, str, str]] = []
        self.calls: list[str] = []
        self.not_answering = 0  # connects whose first request gets no answer yet (its agent still starting)

    def protocol(self) -> LinkedProtocol:
        return LinkedProtocol("fake", "--host", self._client, OpenCodeTracker, OpenCodeActions)

    def _client(self, port: int, username: str, password: str) -> ServerPort:
        self.made.append((port, username, password))
        server = self

        class Client:
            def request(self, method: str, path: str, body: object = None, timeout: float = 5) -> Any:
                server.calls.append(f"{method} {path}")
                if server.not_answering:
                    server.not_answering -= 1
                    raise Unavailable(oc.TIMED_OUT)
                return {"healthy": True}

            @contextmanager
            def events(self) -> Iterator[Iterator[Event]]:
                script = server.scripts.pop(0) if server.scripts else [Unavailable(oc.SILENT)]
                server.calls.append("events")

                def each() -> Iterator[Event]:
                    for item in script:
                        if isinstance(item, Exception):
                            raise item
                        yield item

                yield each()

            def close(self) -> None:
                server.calls.append("close")

        return Client()


def _link(server: FakeServer, owner: Any = lambda _: True, **kw: Any) -> tuple[ServerLink, list[Any]]:
    seen: list[Any] = []
    link = ServerLink(
        "s1", 4096, "u", PASSWORD, server.protocol(), owner=owner, on_event=seen.append,
        on_state=lambda s: seen.append(s), resync=lambda _: seen.append("resync"), **kw,
    )  # fmt: skip
    return link, seen


def _until(link: ServerLink, done: Any) -> None:
    """Runs the link in its thread until `done()`; closes it."""
    link.start()
    deadline = threading.Event()
    for _ in range(200):
        if done():
            break
        deadline.wait(0.01)
    link.close()


def test_a_port_not_the_pane_s_is_never_sent_credentials(caplog: pytest.LogCaptureFixture) -> None:
    server = FakeServer([Event("server.connected")])
    link, seen = _link(server, owner=lambda _: False)
    link.run()
    assert server.made == []  # no client made: no request, no credentials
    assert seen == [LinkState.CLOSED]
    assert "port 4096 is not its pane's listener: not linked" in caplog.text
    assert PASSWORD not in caplog.text


def test_it_resyncs_with_the_stream_open_then_passes_events_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("muxtower.sources.opencode.link.BACKOFF", (0.0,))
    one, two = Event("session.idle", {"sessionID": "ses_1"}), Event("server.heartbeat")
    server = FakeServer([one, two])
    link, seen = _link(server)
    _until(link, lambda: two in seen)
    assert server.made[0] == (4096, "u", PASSWORD)
    assert server.calls[:2] == ["GET /global/health", "events"]
    assert seen[:4] == ["resync", LinkState.UP, one, two]


def test_a_drop_backs_off_and_checks_the_owner_again(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, "muxtower.linked")
    waits: list[float] = []
    asked: list[int] = []
    server = FakeServer([Unavailable(oc.SILENT)], [RuntimeError(PASSWORD)], [Unavailable(oc.UNREACHABLE)])
    link, seen = _link(server, owner=lambda port: asked.append(port) or len(asked) <= 4)

    def wait(seconds: float | None = None) -> bool:
        waits.append(seconds or 0)
        return False

    monkeypatch.setattr(link._stop, "wait", wait)
    link.run()
    assert len(asked) == 5  # before every connect; the fifth says the port is someone else's now
    assert waits == [1.0, 1.0, 1.0, 1.0]  # each was up (resynced) before it dropped: the backoff starts again
    assert seen.count("resync") == 4
    assert seen[-1] == LinkState.CLOSED
    assert "link to port 4096 down: the agent's server stopped sending events" in caplog.text
    assert "link to port 4096 failed (RuntimeError)" in caplog.text
    assert PASSWORD not in caplog.text
    assert PASSWORD not in repr(link)


def test_a_server_that_never_comes_up_backs_off_further(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[float] = []
    server = FakeServer()
    link, _ = _link(server, owner=lambda _: len(waits) < 7)

    def health_fails(port: int, username: str, password: str) -> ServerPort:
        client = server._client(port, username, password)
        monkeypatch.setattr(client, "request", lambda *a, **k: (_ for _ in ()).throw(Unavailable(oc.UNREACHABLE)))
        return client

    link.protocol = LinkedProtocol("fake", "--host", health_fails, OpenCodeTracker, OpenCodeActions)
    monkeypatch.setattr(link._stop, "wait", lambda s=None: waits.append(s or 0) or False)
    link.run()
    assert waits == [1.0, 2.0, 4.0, 8.0, 15.0, 15.0, 15.0]


def test_closing_ends_the_link() -> None:
    server = FakeServer([Event("server.connected")] + [Event("server.heartbeat")] * 10_000)
    link, seen = _link(server)
    _until(link, lambda: LinkState.UP in seen)
    assert link.state == LinkState.CLOSED
    assert "close" in server.calls


def test_a_server_still_starting_is_not_news_until_it_stays_silent(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """It listens before it answers: its first tries say nothing at INFO; one that never answers does, later."""
    caplog.set_level(logging.DEBUG, "muxtower")
    server = FakeServer()
    server.not_answering = 5
    link, seen = _link(server, owner=lambda port: len(server.made) < 5)
    monkeypatch.setattr(link._stop, "wait", lambda seconds=None: False)
    link.run()
    said = [(r.levelno, r.getMessage()) for r in caplog.records if "down:" in r.getMessage()]
    assert [level for level, _ in said] == [logging.DEBUG] * 3 + [logging.INFO] * 2
    assert all(oc.TIMED_OUT in text for _, text in said)
