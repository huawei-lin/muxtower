import asyncio
import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Unavailable
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import METHOD_SINCE, METHODS, OLDEST, PROTOCOL, supports
from muxtower.nodes.source import NodeOutdated
from muxtower.terminal.ports import PaneRef
from tests.test_mcp import _rpc

START = "/v1/accounts/codex/work/login"
CODE = "sample-code; with spaces"


class FakeLoginTerminal:
    def __init__(self) -> None:
        self.started: list[tuple[str, str, dict[str, str], tuple[str, ...]]] = []
        self.live: set[PaneRef] = set()
        self.stopped: list[str] = []
        self.sent: list[tuple[PaneRef, str]] = []
        self.cleared: list[Path] = []

    def start(self, socket: str, home: Path, command: str, env: dict[str, str], unset: tuple[str, ...]) -> PaneRef:
        self.started.append((socket, command, env, unset))
        pane = PaneRef(socket=socket, pane_id="%0")
        self.live.add(pane)
        return pane

    def running(self, pane: PaneRef) -> bool:
        return pane in self.live

    def screen(self, pane: PaneRef) -> str:
        return "Open https://example.com/sign-in"

    def send(self, pane: PaneRef, code: str) -> None:
        self.sent.append((pane, code))

    def stop(self, socket: str, pane: PaneRef | None) -> None:
        self.stopped.append(socket)
        if pane:
            self.live.discard(pane)

    def clear(self, folder: Path) -> None:
        self.cleared.append(folder)
        self.live.clear()


@pytest.fixture
def setup_login(make_app: Callable[..., FastAPI], tmp_path: Path) -> tuple[FastAPI, FakeLoginTerminal, Path]:
    root = tmp_path / "work account"
    root.mkdir()
    bad = tmp_path / "not-a-folder"
    bad.touch()
    app = make_app(accounts=[
        {"id": "work", "runtime": "codex", "config_dir": root},
        {"id": "bad", "runtime": "codex", "config_dir": bad},
    ])  # fmt: skip
    terminal = FakeLoginTerminal()
    app.state.account_logins.terminal = terminal
    return app, terminal, root


def headers(app: FastAPI) -> dict[str, str]:
    _, token = app.state.tokens.create("phone")
    return {"Authorization": f"Bearer {token}"}


def test_account_login_is_ephemeral_and_rechecks_credentials(
    setup_login: tuple[FastAPI, FakeLoginTerminal, Path], caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    app, terminal, root = setup_login
    auth = headers(app)
    caplog.set_level(logging.INFO, logger="muxtower.audit")
    with TestClient(app) as client:
        assert client.get("/v1/accounts", headers=auth).json()[0]["status"] == "missing"
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = (pool.submit(client.post, START, headers=auth) for _ in range(2))
            attempt = first.result().json()["id"]
            assert second.result().json()["id"] == attempt
        url = f"{START}/{attempt}"
        [(socket, command, env, unset)] = terminal.started
        assert command == "codex login"
        assert env == {"CODEX_HOME": str(root)}
        assert "OPENAI_API_KEY" in unset
        response = client.get(url, headers=auth)
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["screen"] == "Open https://example.com/sign-in"
        assert client.post(f"{url}/input", json={"text": CODE}, headers=auth).status_code == 204
        [(pane, code)] = terminal.sent
        assert code == CODE
        assert CODE not in caplog.text
        assert f"text chars={len(CODE)}" in caplog.text
        with app.state.audit.db.connect() as conn:
            rows = conn.execute(
                "SELECT session_id, detail FROM audit_log WHERE action = 'account_login_input'"
            ).fetchall()
        assert [tuple(row) for row in rows] == [(None, f"text chars={len(CODE)}")]

        (root / "auth.json").write_text('{"OPENAI_API_KEY": "synthetic"}')
        terminal.live.remove(pane)
        assert client.get(url, headers=auth).json() == {"screen": None, "status": "present", "timed_out": False}
        assert client.get("/v1/accounts", headers=auth).json()[0]["status"] == "present"
        assert terminal.stopped == [socket]
        assert client.post(f"{url}/input", json={"text": CODE}, headers=auth).status_code == 409


def test_login_pane_cannot_enter_session_history(
    setup_login: tuple[FastAPI, FakeLoginTerminal, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    app, _, _ = setup_login
    auth = headers(app)
    client = TestClient(app)
    team_call = {"name": "my_team", "arguments": {}}
    listing = {"name": "list_sessions", "arguments": {"all": True}}
    before = {call["name"]: _rpc(client, auth, "tools/call", call) for call in (team_call, listing)}
    events = []
    monkeypatch.setattr(app.state.bus, "publish", lambda *event: events.append(event))

    attempt = client.post(START, headers=auth).json()["id"]
    assert client.get(f"{START}/{attempt}", headers=auth).json()["screen"]
    assert not events  # there is no session change or notification to dispatch
    app.state.monitor.tick()
    assert client.get("/v1/sessions", headers=auth).json() == []
    assert app.state.hub.api.sessions() == []
    assert client.get("/v1/search", params={"q": "sign-in"}, headers=auth).json()["hits"] == []
    assert client.get("/v1/projects/acme/activity", headers=auth).json()["members"] == []
    for call in (team_call, listing):
        assert _rpc(client, auth, "tools/call", call) == before[call["name"]]
    for action in ("archive", "resume", "continue", "summary"):
        response = client.post(f"/v1/sessions/{attempt}/{action}", headers=auth)
        assert response.status_code == 404, (action, response.json())
    assert not app.state.sessions.repo.list()
    assert not app.state.archiver.archive_store.repo.list()
    app.state.account_logins.close()


def test_auth_and_config_are_required(
    setup_login: tuple[FastAPI, FakeLoginTerminal, Path],
) -> None:
    app, terminal, root = setup_login
    auth = headers(app)
    with TestClient(app) as client:
        for path in ("/v1/accounts", f"{START}/anything"):
            assert client.get(path).status_code == 401
        assert client.post(START).status_code == 401
        assert client.post(f"{START}/anything/input", json={"text": CODE}).status_code == 401
        for path in ("bad", "default", "unknown", "work;echo"):
            assert client.post(f"/v1/accounts/codex/{path}/login", headers=auth).status_code == 404
        assert client.post("/v1/accounts/unknown/work/login", headers=auth).status_code == 404
        root.rmdir()
        root.touch()
        assert client.post(START, headers=auth).status_code == 409
        assert terminal.started == []
        root.unlink()

        attempt = client.post(START, headers=auth).json()["id"]
        url = f"{START}/{attempt}/input"
        for body in ({"text": [CODE]}, {"text": CODE + "\nmore"}, {"text": CODE, "command": CODE}):
            response = client.post(url, json=body, headers=auth)
            assert response.status_code == 400
            assert CODE not in response.text
        assert terminal.sent == []


def test_reaps_timeout_without_a_reader_and_cleans_up_on_shutdown(
    setup_login: tuple[FastAPI, FakeLoginTerminal, Path],
) -> None:
    app, terminal, _ = setup_login
    auth = headers(app)
    app.state.account_logins.timeout = 0.01
    with TestClient(app) as client:
        first = client.post(START, headers=auth).json()["id"]
        until = time.monotonic() + 4
        while not terminal.stopped and time.monotonic() < until:
            time.sleep(0.02)
        assert terminal.stopped == [terminal.started[0][0]]
        assert client.get(f"{START}/{first}", headers=auth).json() == {
            "screen": None,
            "status": "missing",
            "timed_out": True,
        }
        app.state.account_logins.timeout = 600
        assert client.post(START, headers=auth).json()["id"] != first
        assert client.get(f"{START}/{first}", headers=auth).json()["timed_out"]
        assert len(terminal.live) == 1
    assert not terminal.live
    assert terminal.stopped == [item[0] for item in terminal.started]


def test_account_login_routes_to_the_node_and_gates_older_links(
    setup_login: tuple[FastAPI, FakeLoginTerminal, Path], make_app: Callable[..., FastAPI],
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    node, terminal, root = setup_login
    hub = make_app(state_dir=tmp_path / "hub")
    name, _ = hub.state.nodes.claim("build-box")

    async def unused(_: Any) -> None:
        pytest.fail("expected the link adapter to handle the call")

    link = NodeLink(name, unused, unused)
    monkeypatch.setattr(hub.state.nodes, "link_of", lambda target: link if target == name else pytest.fail(target))

    async def call(method: str, params: dict[str, Any], _timeout: float) -> Any:
        assert method in METHODS
        return await asyncio.to_thread(node.state.hub.api.handle, method, params)

    monkeypatch.setattr(link, "call", call)
    loop = asyncio.new_event_loop()  # the hub's link loop: the real `_call_link` runs, its version check too
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(hub.state.nodes, "loop", loop)
    try:
        with TestClient(hub) as client:
            auth = headers(hub)
            query = {"node": name}
            link.protocol_version = METHOD_SINCE["start_account_login"] - 1
            response = client.post(START, params=query, headers=auth)
            assert response.status_code == 409
            assert "Update the node" in response.json()["detail"]
            assert not terminal.started

            link.protocol_version = PROTOCOL
            assert client.get("/v1/accounts", params=query, headers=auth).json()[0]["status"] == "missing"
            attempt = client.post(START, params=query, headers=auth).json()["id"]
            url = f"{START}/{attempt}"
            assert terminal.started[0][2] == {"CODEX_HOME": str(root)}
            assert client.get(url, params=query, headers=auth).json()["screen"]
            assert client.post(f"{url}/input", params=query, headers=auth, json={"text": CODE}).status_code == 204
            assert terminal.sent[0][1] == CODE
            assert hub.state.directory.list() == []
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(5)
        loop.close()
    node.state.account_logins.close()


def test_an_older_link_is_told_to_update_for_any_newer_method(make_app: Callable[..., FastAPI]) -> None:
    hub = make_app()
    source = hub.state.node_sessions

    async def unused(_: Any) -> None:
        pytest.fail("an older node is never asked")

    link = NodeLink("build-box", unused, unused)
    assert PROTOCOL == max(METHOD_SINCE.values())
    for method, since in METHOD_SINCE.items():
        assert method in METHODS
        link.protocol_version = since - 1
        with pytest.raises(NodeOutdated, match="Update the node build-box"):
            source._call_link(link, method, {}, 1)
    assert supports(OLDEST, "screen")


def test_reap_closes_a_failing_attempt_and_one_whose_account_left_the_config(
    setup_login: tuple[FastAPI, FakeLoginTerminal, Path], monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    app, terminal, _ = setup_login
    logins = app.state.account_logins
    first = logins.start("codex", "work")

    def broken(_: PaneRef) -> bool:
        raise RuntimeError("pane text: sample-code")

    with monkeypatch.context() as patch:
        patch.setattr(terminal, "running", broken)
        logins.reap()
    assert "sample-code" not in caplog.text
    assert "RuntimeError" in caplog.text
    assert not terminal.live
    assert logins.screen("codex", "work", first.id).status == "unreadable"

    second = logins.start("codex", "work")
    assert second.id != first.id and len(terminal.live) == 1
    monkeypatch.delitem(logins.accounts.entries, "work")
    logins.reap()
    assert not terminal.live
    assert logins._attempts["work"].result.status == "unreadable"
    assert terminal.stopped == [socket for socket, *_ in terminal.started]


async def test_reap_loop_survives_a_failed_pass(
    setup_login: tuple[FastAPI, FakeLoginTerminal, Path], monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    app, _, _ = setup_login
    logins = app.state.account_logins
    passes: list[int] = []
    done = asyncio.Event()
    loop = asyncio.get_running_loop()

    def reap() -> None:
        passes.append(1)
        if len(passes) == 1:
            raise RuntimeError("one bad pass")
        loop.call_soon_threadsafe(done.set)

    monkeypatch.setattr(logins, "reap", reap)
    task = asyncio.create_task(logins.run_loop())
    try:
        await asyncio.wait_for(done.wait(), 5)
    finally:
        task.cancel()
    assert len(passes) >= 2


def test_login_sockets_live_in_the_daemons_own_folder(
    setup_login: tuple[FastAPI, FakeLoginTerminal, Path], tmp_path: Path,
) -> None:  # fmt: skip
    app, terminal, _ = setup_login
    logins = app.state.account_logins
    folder = tmp_path / "state" / "login-sockets"
    assert logins.sockets == folder
    logins.sockets = tmp_path / ("long" * 30)
    with pytest.raises(Unavailable, match="too long"):
        logins.start("codex", "work")
    assert not terminal.started
    logins.sockets = folder
    with TestClient(app) as client:
        assert terminal.cleared == [folder]  # what a killed run left
        client.post(START, headers=headers(app))
        [(socket, *_)] = terminal.started
        assert Path(socket).parent == folder
    assert terminal.cleared == [folder, folder]


def test_startup_warns_when_the_state_folder_is_too_long_for_a_login(
    setup_login: tuple[FastAPI, FakeLoginTerminal, Path], tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    app, terminal, _ = setup_login
    logins = app.state.account_logins
    caplog.set_level(logging.WARNING, logger="muxtower.account_login")
    logins.sweep()
    assert "too long" not in caplog.text
    logins.sockets = tmp_path / ("long" * 30)
    logins.sweep()
    [record] = [r for r in caplog.records if "too long" in r.getMessage()]
    assert record.levelno == logging.WARNING and "max 103 bytes" in record.getMessage()
    assert terminal.cleared[-1] == logins.sockets  # still clears what it can
