"""The limiter on failed tokens (`auth/failed.py`): who gets a 429 and when, that a generated token always works, and
that nothing tells a right guessable token from a wrong one while limited. Made-up addresses and tokens only."""

import asyncio
import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import HTTPConnection
from starlette.testclient import WebSocketDenialResponse
from starlette.websockets import WebSocketDisconnect

from muxtower.auth import failed as failed_module
from muxtower.auth.failed import FailedTokens
from muxtower.config import FailedTokenSettings, load_settings
from muxtower.net import ClientAddress, normal
from muxtower.nodes.store import Joined
from tests.test_security_counting import CANARY, PUBLIC, _fill

GUESSER = "203.0.113.7"
SHARED = "a-word-the-owner-chose"
SETTINGS = {"pairing.mode": "shared", "pairing.shared_token": SHARED}
MakeApp = Callable[..., FastAPI]


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def at(app: FastAPI, address: str = GUESSER, **headers: str) -> TestClient:
    return TestClient(app, client=(address, 50000), headers=headers)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def guess(client: TestClient, count: int, prefix: str = "guess") -> list[int]:
    return [client.get("/v1/me", headers=bearer(f"{prefix}-{i}")).status_code for i in range(count)]


def refused_socket(client: TestClient, path: str = "/v1/stream", **kwargs: Any) -> int:
    """The status of a refused handshake, or the code of a socket closed instead."""
    try:
        with client.websocket_connect(path, **kwargs) as ws:
            ws.receive_text()
    except WebSocketDenialResponse as denied:
        return denied.status_code
    except WebSocketDisconnect as closed:
        return closed.code
    raise AssertionError("the socket was let in")


def test_the_twenty_first_different_wrong_token_gets_a_429(app: FastAPI) -> None:
    client = at(app)
    assert guess(client, 22) == [401] * 20 + [429] * 2
    res = client.get("/v1/me", headers=bearer("another"))
    assert 590 <= int(res.headers["retry-after"]) <= 600 and "x-muxtower-auth" not in res.headers
    assert res.json()["detail"].startswith("too many wrong tokens from this address")
    assert guess(at(app, "198.51.100.4"), 1) == [401]  # another address
    assert client.get("/v1/me").status_code == 401  # nothing presented: as ever
    assert client.get("/v1/health", headers=bearer("another")).status_code == 200


def test_one_wrong_token_tried_for_ever_limits_nothing(app: FastAPI) -> None:
    client = at(app)
    assert {client.get("/v1/me", headers=bearer("revoked-long-ago")).status_code for _ in range(100)} == {401}
    assert refused_socket(client, subprotocols=["muxtower", "bearer.revoked-long-ago"]) == 4401
    assert guess(client, 20) == [401] * 19 + [429]  # it was one, over a socket too


def test_an_address_is_let_go_when_it_was_told(app: FastAPI) -> None:
    clock = app.state.failed_tokens.clock = Clock()
    client = at(app)
    guess(client, 1, "first")
    clock.now += 100
    guess(client, 19)
    told = client.get("/v1/me", headers=bearer("x")).headers["retry-after"]
    assert told == "501"
    clock.now += 499
    assert client.get("/v1/me", headers=bearer("x")).status_code == 429  # and trying meanwhile added nothing
    clock.now += 2
    assert guess(client, 2, "later") == [401, 429]  # one place was free


def test_generated_tokens_work_from_a_limited_address_after_a_restart_too(make_app: MakeApp) -> None:
    before = make_app(**SETTINGS)
    _, device = before.state.tokens.create("phone")
    _, node = before.state.nodes.claim("build-box")
    cookie = before.state.stream_cookies.issue("phone")
    app = make_app(**SETTINGS)  # the same state, an empty limiter, and the guesser is there first
    client = at(app)
    assert guess(client, 21)[-1] == 429
    assert client.get("/v1/me", headers=bearer(device)).status_code == 200
    with client.websocket_connect("/v1/stream", subprotocols=["muxtower", f"bearer.{device}"]):
        pass
    with client.websocket_connect("/v1/nodes/link", subprotocols=["muxtower", f"bearer.{node}"]) as link:
        assert link.receive_json()["event"] == "hub"
    headers = {"origin": "http://testserver", "cookie": f"muxtower_stream={cookie}"}
    with client.websocket_connect("/v1/stream", headers=headers):
        pass


def test_a_right_and_a_wrong_shared_token_are_not_told_apart_while_limited(
    make_app: MakeApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make_app(**SETTINGS)
    app.state.failed_tokens.clock = Clock()
    client = at(app)
    guess(client, 20)
    compared: list[bytes] = []
    real = failed_module.secrets.compare_digest

    def compare(a: Any, b: Any) -> bool:
        compared.append(b)
        return bool(real(a, b))

    monkeypatch.setattr("muxtower.auth.service.secrets.compare_digest", compare)
    lookups: list[str] = []
    find = app.state.tokens.repo.find_by_hash
    monkeypatch.setattr(app.state.tokens.repo, "find_by_hash", lambda h: (lookups.append(h), find(h))[1])
    right, wrong = (client.get("/v1/me", headers=bearer(t)) for t in (SHARED, "a-word-nobody-chose"))
    assert (right.status_code, right.content, dict(right.headers)) == (429, wrong.content, dict(wrong.headers))
    assert SHARED.encode() not in compared and len(compared) == 2 and len(lookups) == 2  # the same work for both
    for path in ("/v1/stream?access_token=", "/v1/nodes/link?access_token="):
        if "stream" in path:
            assert refused_socket(client, path + SHARED) == refused_socket(client, path + "wrong") == 429


def test_the_shared_token_goes_on_working_where_it_worked(make_app: MakeApp) -> None:
    app = make_app(**SETTINGS)
    clock = app.state.failed_tokens.clock = Clock()
    home, elsewhere = at(app), at(app, "198.51.100.4")
    assert home.get("/v1/me", headers=bearer(SHARED)).status_code == 200
    guess(home, 20)
    guess(elsewhere, 20)
    assert home.get("/v1/me", headers=bearer(SHARED)).status_code == 200
    assert home.get("/v1/me", headers=bearer("wrong")).status_code == 429
    assert elsewhere.get("/v1/me", headers=bearer(SHARED)).status_code == 429  # new there: it waits
    clock.now += 601
    assert elsewhere.get("/v1/me", headers=bearer(SHARED)).status_code == 200


def test_a_burst_gets_no_more_comparisons_than_the_limit(make_app: MakeApp, monkeypatch: pytest.MonkeyPatch) -> None:
    """Forty wrong shared tokens checked at the same moment, none answered before all have asked."""
    app = make_app(**SETTINGS)
    verify, lock, compared = app.state.tokens.verify, threading.Lock(), []
    together = threading.Barrier(40, timeout=10)

    def checked(presented: str, *, guessable: bool) -> Any:
        if guessable:
            with lock:
                compared.append(presented)
        together.wait()
        return verify(presented, guessable=guessable)

    monkeypatch.setattr(app.state.tokens, "verify", checked)

    async def burst() -> list[int]:
        transport = httpx.ASGITransport(app=app, client=(GUESSER, 50000))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            asked = [client.get("/v1/me", headers=bearer(f"burst-{i}")) for i in range(40)]
            return [r.status_code for r in await asyncio.gather(*asked)]

    statuses = asyncio.run(burst())
    assert len(compared) == 20
    assert sorted(statuses) == [401] * 20 + [429] * 20
    assert app.state.failed_tokens._places == {}


def test_a_request_cancelled_before_its_token_is_checked_leaves_no_place_held(
    make_app: MakeApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stream's token is checked in a thread, which goes on when the request is gone."""
    app = make_app(**SETTINGS)
    limiter = app.state.failed_tokens
    may_guess, reached, go, checked = limiter.may_guess, threading.Event(), threading.Event(), threading.Event()

    def delayed(conn: HTTPConnection) -> bool:
        reached.set()
        go.wait(10)
        try:
            return bool(may_guess(conn))
        finally:
            checked.set()

    monkeypatch.setattr(limiter, "may_guess", delayed)
    scope = {
        "type": "websocket", "path": "/v1/stream", "raw_path": b"/v1/stream", "root_path": "", "scheme": "ws",
        "query_string": b"access_token=wrong", "headers": [(b"host", b"testserver")], "client": (GUESSER, 50000),
        "server": ("testserver", 80), "subprotocols": [], "extensions": {},
    }  # fmt: skip

    async def receive() -> dict[str, Any]:
        return {"type": "websocket.connect"}

    async def send(_message: Any) -> None:
        raise AssertionError("a cancelled request answers nothing")

    async def cancelled() -> None:
        request = asyncio.create_task(app(scope, receive, send))
        assert await asyncio.to_thread(reached.wait, 10)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        go.set()
        assert await asyncio.to_thread(checked.wait, 10)

    asyncio.run(cancelled())
    assert limiter._places == {}


def test_an_unexpanded_mcp_token_is_never_compared(make_app: MakeApp) -> None:
    """It counts as nothing presented, so it must not be a way to guess: not even a right one gets in."""
    odd = "${a-shared-token-of-this-form}"
    app = make_app(**{"pairing.mode": "shared", "pairing.shared_token": odd})
    client = at(app)
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    codes = {client.post("/v1/mcp", json=body, headers=bearer(t)).status_code for t in (odd, "${other}")}
    assert codes == {401} and app.state.incidents.tracker.counted == 0
    assert client.post("/v1/mcp", json=body, headers=bearer("${not-closed")).status_code == 401
    assert app.state.incidents.tracker.counted == 1  # anything else is compared, and counts


def test_a_place_is_held_once_per_token_and_given_back() -> None:
    limiter = FailedTokens(ClientAddress([]), FailedTokenSettings(attempts=5), Clock())
    one, two = _conn(GUESSER, "right"), _conn(GUESSER, "right")
    assert limiter.may_guess(one) and limiter.may_guess(two)  # one app's requests, all with its token
    others = [_conn(GUESSER, f"t{i}") for i in range(5)]
    assert [limiter.may_guess(c) for c in others] == [True] * 4 + [False]
    assert limiter.failed(others[4], wrong=True) == 1  # nothing left for now, and a short wait
    limiter.released(one)
    limiter.released(one)  # twice is once
    assert not limiter.may_guess(_conn(GUESSER, "t9"))
    limiter.released(two)
    assert limiter.may_guess(_conn(GUESSER, "t9"))
    assert limiter.failed(others[0], wrong=True) is None
    assert limiter.may_guess(_conn(GUESSER, "t0"))  # counted already: no place needed
    assert not limiter.may_guess(_conn(GUESSER, "t10"))


def test_a_right_token_not_compared_never_reads_as_a_revoked_one(make_app: MakeApp) -> None:
    """The address is let go between the check of the token and the answer: still a 429, as a 401 of the daemon's
    makes the app drop it."""
    app = make_app(**SETTINGS)
    clock = app.state.failed_tokens.clock = Clock()
    client = at(app)
    guess(client, 20)
    find = app.state.tokens.repo.find_by_hash

    def slow(token_hash: str) -> Any:
        clock.now += 601
        return find(token_hash)

    app.state.tokens.repo.find_by_hash = slow
    assert client.get("/v1/me", headers=bearer(SHARED)).status_code == 429


def test_a_stale_token_of_our_own_is_answered_as_a_wrong_one(app: FastAPI) -> None:
    signer = app.state.stream_cookies
    expired = f"muxtower_stream=cGhvbmU.1000000000.{signer._sig('cGhvbmU.1000000000')}"
    headers = {"origin": "http://testserver", "cookie": expired}
    client = at(app)
    assert [refused_socket(client, headers=headers) for _ in range(3)] == [4401] * 3
    guess(client, 20)
    assert refused_socket(client, headers=headers) == 429


def test_every_way_in_counts_and_is_limited(app: FastAPI) -> None:
    client = at(app)
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}

    def mcp(token: str) -> int:
        return client.post("/v1/mcp", json=body, headers=bearer(token)).status_code

    def link(token: str) -> int:
        return refused_socket(client, "/v1/nodes/link", subprotocols=["muxtower", f"bearer.{token}"])

    for i in range(5):
        assert mcp(f"session.s1.wrong-{i}") == 401
        assert link(f"mxn_wrong-{i}") == 4401
        assert refused_socket(client, f"/v1/stream?access_token=q-{i}") == 4401
        assert client.get("/v1/me", headers={"Authorization": f"Basic b-{i}"}).status_code == 401
    assert mcp("session.s1.more") == link("mxn_more") == refused_socket(client, "/v1/stream?access_token=q") == 429
    assert refused_socket(client, "/v1/nodes/link", subprotocols=["muxtower"]) == 4401  # nothing presented


def test_every_route_answers_429_to_a_wrong_token_and_not_to_a_valid_one(app: FastAPI) -> None:
    """The class, not the instance: a new route that checks a token is limited without anyone wiring it."""
    _, good = app.state.tokens.create("phone")
    client = at(app)
    guess(client, 20)
    walked = 0
    for route, methods in app.openapi()["paths"].items():
        if route in PUBLIC or not route.startswith("/v1/"):
            continue
        for method in sorted(m.upper() for m in methods):
            path = _fill(route)
            wrong = client.request(method, path, headers=bearer(CANARY))
            assert wrong.status_code not in (401, 403), (method, path)
            if wrong.status_code == 429:
                walked += 1
                assert "retry-after" in wrong.headers
            assert client.request(method, path, headers=bearer(good)).status_code not in (401, 403, 429), (method, path)
    assert walked > 50


def test_a_refused_origin_counts_for_nothing(app: FastAPI) -> None:
    app.state.origins.websocket_allowed = lambda _origin, _host: False
    client = at(app)
    assert {refused_socket(client, f"/v1/stream?access_token=page-{i}") for i in range(25)} == {4403}
    assert app.state.incidents.tracker.counted == 0
    assert guess(client, 1) == [401]
    guess(client, 20)
    assert refused_socket(client, "/v1/stream?access_token=page") == 4403  # limited or not


def test_the_incident_goes_on_counting(app: FastAPI) -> None:
    guess(at(app), 50)
    assert app.state.incidents.tracker.counted == 50
    assert app.state.incidents.tracker.incident.attempts == 50


@pytest.mark.parametrize(
    ("peer", "forwarded"),
    [("127.0.0.1", ""), ("::1", ""), ("172.20.0.3", ""), ("172.20.0.3", "not an address"), ("a-socket", "")],
)
def test_a_client_nobody_can_tell_is_never_limited(make_app: MakeApp, peer: str, forwarded: str) -> None:
    app = make_app(trusted_proxies=["127.0.0.1/32", "172.20.0.0/16"])
    client = at(app, peer, **({"X-Forwarded-For": forwarded} if forwarded else {}))
    assert set(guess(client, 30)) == {401}
    assert app.state.incidents.tracker.counted == 30  # told all the same


def test_clients_behind_a_trusted_proxy_are_limited_apart(app: FastAPI) -> None:
    guesser, owner = (at(app, "127.0.0.1", **{"X-Forwarded-For": a}) for a in (GUESSER, "198.51.100.4"))
    assert guess(guesser, 21)[-1] == 429
    assert guess(owner, 1) == [401]
    # Written by the client itself, not a proxy we trust: ignored.
    rotating = [at(app, "198.51.100.9", **{"X-Forwarded-For": f"203.0.113.{i}"}) for i in range(100, 121)]
    assert [guess(c, 1, f"r{i}")[0] for i, c in enumerate(rotating)] == [401] * 20 + [429]


def test_one_ipv6_64_is_one_address(app: FastAPI) -> None:
    assert [guess(at(app, f"2001:db8::{i:x}"), 1, f"g{i}")[0] for i in range(1, 22)] == [401] * 20 + [429]
    assert guess(at(app, "2001:db8:0:1::1"), 1) == [401]


def test_an_ipv6_zone_is_dropped(app: FastAPI) -> None:
    """What follows the % is text of the sender's: never shown, and never an error."""
    assert normal("fe80::1%pay-here") == "fe80::1"
    client = at(app, "127.0.0.1", **{"X-Forwarded-For": "fe80::1%pay-here"})
    assert guess(client, 21)[-1] == 429
    assert client.post("/v1/pair/claim", json={"code": "ABCD-EFGH", "device_name": "laptop"}).status_code == 401


def test_pairing_goes_on_at_a_limited_address(app: FastAPI) -> None:
    client = at(app)
    guess(client, 21)
    code = app.state.pairing.create_code("phone").code
    claimed = client.post("/v1/pair/claim", json={"code": code, "device_name": "laptop"})
    assert claimed.status_code == 200
    assert client.get("/v1/me", headers=bearer(claimed.json()["token"])).status_code == 200


def test_the_429_reaches_an_app_at_another_origin(app: FastAPI) -> None:
    client = at(app, origin="https://app.example")
    guess(client, 20)
    res = client.get("/v1/me", headers=bearer("x"))
    assert res.status_code == 429 and res.headers["access-control-allow-origin"] == "*"
    assert "Retry-After" in res.headers["access-control-expose-headers"]


def test_off_changes_nothing(make_app: MakeApp) -> None:
    app = make_app(**{"failed_tokens.enabled": False, **SETTINGS})
    client = at(app)
    assert set(guess(client, 40)) == {401}
    assert client.get("/v1/me", headers=bearer(SHARED)).status_code == 200


def test_settings_that_are_none_fall_back(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    def read(text: str) -> FailedTokenSettings:
        file = tmp_path / "config.toml"
        file.write_text(text)
        return load_settings(config_file=file, env={}).failed_tokens

    assert read("[failed_tokens]\nattempts = 30\nwindow_seconds = 60\n") == FailedTokenSettings(
        attempts=30, window_seconds=60
    )
    bad = read('[failed_tokens]\nenabled = "maybe"\nattempts = 0\nwindow_seconds = 120\n')
    assert bad == FailedTokenSettings(window_seconds=120)
    assert "failed_tokens.enabled" in caplog.text and "failed_tokens.attempts" in caplog.text
    assert read("failed_tokens = 3\n") == FailedTokenSettings()
    off = load_settings(config_file=tmp_path / "none.toml", env={"MUXTOWER_FAILED_TOKENS_ENABLED": "false"})
    assert off.failed_tokens.enabled is False


def test_nothing_presented_is_logged_or_shown(app: FastAPI, caplog: pytest.LogCaptureFixture) -> None:
    client = at(app)
    with caplog.at_level(logging.DEBUG):
        for i in range(30):
            client.get("/v1/me", headers=bearer(f"{CANARY}-{i}"))
    told = [r.getMessage() for r in caplog.records if "different wrong tokens" in r.getMessage()]
    assert len(told) == 1 and told[0].startswith(f"{GUESSER} presented 20 different")
    limiter = app.state.failed_tokens
    digests = [d for a in limiter._failed.values() for d in a.tokens]
    shown = caplog.text + repr(limiter) + repr(limiter._failed)
    assert len(digests) == 20 and CANARY not in shown
    assert not any(d.hex() in shown or repr(d) in shown for d in digests)


def _conn(address: str, token: str) -> HTTPConnection:
    headers = [(b"authorization", f"Bearer {token}".encode())]
    return HTTPConnection({"type": "http", "headers": headers, "client": (address, 1), "query_string": b""})


def test_memory_is_bounded_under_a_flood_of_addresses(caplog: pytest.LogCaptureFixture) -> None:
    clock = Clock()
    limiter = FailedTokens(ClientAddress([]), FailedTokenSettings(attempts=5), clock)
    for i in range(5000):
        clock.now += 0.001
        address = f"2001:db8:{i:x}::1"
        for n in range(5):
            assert limiter.failed(_conn(address, f"t{n}"), wrong=True) is None
        limiter.worked(_conn(address, "x"))
    assert len(limiter._failed) == failed_module.ADDRESSES_CAP
    assert len(limiter._worked) == failed_module.WORKED_CAP
    assert limiter.hold(_conn(address, "x"))
    assert len(caplog.records) == 1  # one line, not one per address
    clock.now += 700
    limiter.failed(_conn("203.0.113.9", "t"), wrong=True)
    assert list(limiter._failed) == ["203.0.113.9"]


def test_an_untrusted_private_proxy_is_told_once_before_anything_is_limited(
    make_app: MakeApp, caplog: pytest.LogCaptureFixture
) -> None:
    app = make_app(trusted_proxies=["127.0.0.1/32", "172.20.0.0/16"])
    forwarded = {"X-Forwarded-For": GUESSER}
    for peer in ("192.168.7.2", "192.168.7.2", "100.64.0.9", "172.20.0.3", "127.0.0.1", "198.51.100.9"):
        at(app, peer, **forwarded).get("/v1/health")
    at(app, "192.168.7.5").get("/v1/health")  # sends none
    told = [r.getMessage().split()[0] for r in caplog.records if "not in trusted_proxies" in r.getMessage()]
    assert told == ["192.168.7.2", "100.64.0.9"]
    assert guess(at(app, "192.168.7.2", **forwarded), 21)[-1] == 429  # told, not exempt
    for i in range(50):
        at(app, f"192.168.8.{i}", **forwarded).get("/v1/health")
    assert sum("not in trusted_proxies" in r.getMessage() for r in caplog.records) == 16


@contextmanager
def served(app: FastAPI) -> Iterator[int]:
    """The app on a real uvicorn, on a free port of this machine."""
    config = uvicorn.Config(app, host="127.0.0.1", port=0, proxy_headers=False, lifespan="off", log_config=None)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        until = time.monotonic() + 10
        while not server.started and time.monotonic() < until:
            time.sleep(0.01)
        yield server.servers[0].sockets[0].getsockname()[1]
    finally:
        server.should_exit = True
        thread.join(10)


@pytest.fixture
def server_log(caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> pytest.LogCaptureFixture:
    """What uvicorn logs, whatever log config a server of an earlier test left its loggers with."""
    for name in ("uvicorn", "uvicorn.error"):
        monkeypatch.setattr(logging.getLogger(name), "propagate", True)
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    return caplog


def test_a_node_refused_while_limited_keeps_its_hub(make_app: MakeApp, server_log: pytest.LogCaptureFixture) -> None:
    """Over a real server: a 429 handshake in the access log, which the node takes for a hub to try again."""
    hub_app = make_app()
    guess(at(hub_app), 20)
    node_app = make_app(state_dir=make_app().state.settings.state_dir / "node")
    client = node_app.state.hub
    client.headers = {"X-Forwarded-For": GUESSER}

    async def link(until: Callable[[], bool]) -> None:
        task = asyncio.create_task(client.run_loop())
        for _ in range(500):
            if until():
                break
            await asyncio.sleep(0.01)
        task.cancel()

    with served(hub_app) as port:
        client.store.save(Joined(url=f"http://127.0.0.1:{port}", name="build-box", token="mxn_wrong"))
        asyncio.run(link(lambda: client.error is not None))
        assert client.error == "the hub answered 429" and client.store.load() is not None
        assert any('"WebSocket /v1/nodes/link" 429' in r.getMessage() for r in server_log.records)
        client.headers, client.error = {"X-Forwarded-For": "198.51.100.4"}, None
        asyncio.run(link(lambda: client.error is not None))
        assert client.store.load() is None  # not limited: told that it was removed, as ever
