"""Which refusals count as a failed credential, through the real app and its middleware; and that the answers
themselves (status, X-Muxtower-Auth) are what they were, so fail2ban sees no change. Made-up addresses only."""

import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.errors import Forbidden, Unauthorized
from muxtower.nodes.protocol import error_of
from muxtower.security.models import FailureKind, Mark, NotAGuess
from tests.fakes import FakeTmux

PEER = ("203.0.113.7", 50000)
DAEMON_401 = {"x-muxtower-auth": "invalid-credentials"}
CANARY = "mxt_canary_guess_0123456789abcdef"


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app, client=PEER)


@pytest.fixture
def kinds(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> list[FailureKind]:
    """Every failure the middleware counts, by kind."""
    tracker = app.state.incidents.tracker
    seen: list[FailureKind] = []
    original = tracker.failed

    def failed(kind: FailureKind, address: Any, now: datetime) -> bool:
        seen.append(kind)
        return bool(original(kind, address, now))

    monkeypatch.setattr(tracker, "failed", failed)
    return seen


def test_a_wrong_device_token_counts_and_none_at_all_does_not(client: TestClient, kinds: list[FailureKind]) -> None:
    wrong = client.get("/v1/me", headers={"Authorization": f"Bearer {CANARY}"})
    assert wrong.status_code == 401 and wrong.headers["x-muxtower-auth"] == "invalid-credentials"
    assert kinds == [FailureKind.DEVICE_TOKEN]
    for headers in ({}, {"Authorization": "Bearer "}, {"Authorization": "Bearer"}):
        res = client.get("/v1/me", headers=headers)
        assert res.status_code == 401 and res.headers["x-muxtower-auth"] == "invalid-credentials"
    assert kinds == [FailureKind.DEVICE_TOKEN]
    client.get("/v1/me", headers={"Authorization": "Basic YWRtaW46YWRtaW4="})
    assert kinds == [FailureKind.DEVICE_TOKEN] * 2


def test_the_commands_token_refused_for_its_kind_is_no_failure(
    app: FastAPI, client: TestClient, kinds: list[FailureKind]
) -> None:
    _, token = app.state.tokens.create("spare")
    app.state.tokens.repo.remove("spare")
    app.state.tokens.extra[CLI_TOKEN_NAME] = token
    res = client.put("/v1/sessions/s1/notify", json={"level": "all"}, headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 409 and kinds == []


def test_a_wrong_pairing_code_counts_and_the_limiters_429_does_not(
    client: TestClient, kinds: list[FailureKind]
) -> None:
    statuses = [
        client.post("/v1/pair/claim", json={"code": "ABCD-EFGH", "device_name": "laptop"}).status_code
        for _ in range(12)
    ]
    assert statuses == [401] * 10 + [429] * 2
    assert kinds == [FailureKind.PAIR_CODE] * 10


def test_a_wrong_node_claim_code_counts_as_a_pairing_code(client: TestClient, kinds: list[FailureKind]) -> None:
    res = client.post("/v1/nodes/claim", json={"code": "ABCD-EFGH", "name": "build-box"})
    assert res.status_code == 401 and res.headers["x-muxtower-auth"] == "invalid-credentials"
    assert kinds == [FailureKind.PAIR_CODE]


def test_mcp_session_tokens_count_and_an_unexpanded_one_does_not(client: TestClient, kinds: list[FailureKind]) -> None:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert client.post("/v1/mcp", json=body, headers={"Authorization": "Bearer session.s1.wrong"}).status_code == 401
    assert client.post("/v1/mcp", json=body, headers={"Authorization": f"Bearer {CANARY}"}).status_code == 401
    unexpanded = client.post("/v1/mcp", json=body, headers={"Authorization": "Bearer ${MUXTOWER_MCP_TOKEN}"})
    assert unexpanded.status_code == 401 and unexpanded.headers["x-muxtower-auth"] == "invalid-credentials"
    assert client.post("/v1/mcp", json=body).status_code == 401
    assert kinds == [FailureKind.SESSION_TOKEN, FailureKind.DEVICE_TOKEN]


def _launch(client: TestClient, auth: dict[str, str], tmp_path: Path) -> str:
    res = client.post("/v1/sessions", json={"runtime": "claude", "cwd": str(tmp_path)}, headers=auth)
    assert res.status_code == 201, res.text
    return str(res.json()["id"])


def test_a_stale_hook_token_of_our_own_answers_the_same_and_does_not_count(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, kinds: list[FailureKind]
) -> None:
    session_id = _launch(client, auth, tmp_path)
    token = next(iter(tmux.panes.values())).env["MUXTOWER_HOOK_TOKEN"]
    body = {"hook_event_name": "Stop", "last_assistant_message": "done"}
    headers = {"Authorization": f"Bearer {token}", "X-Muxtower-Session": session_id}
    missing = client.post("/v1/hooks/claude-code", json=body, headers={"X-Muxtower-Session": session_id})
    assert missing.status_code == 401 and kinds == []
    wrong = client.post("/v1/hooks/claude-code", json=body, headers={**headers, "Authorization": "Bearer nope"})
    assert kinds == [FailureKind.SESSION_TOKEN]
    record = app.state.sessions.repo.get(session_id)
    app.state.sessions.repo.upsert(replace(record, interrupted_at=datetime.now(UTC)))
    stale = client.post("/v1/hooks/claude-code", json=body, headers=headers)
    # Byte for byte the answer a wrong token gets: only the count tells them apart.
    assert (stale.status_code, stale.content, dict(stale.headers)) == (
        wrong.status_code, wrong.content, dict(wrong.headers),
    )  # fmt: skip
    assert kinds == [FailureKind.SESSION_TOKEN]


def _socket(client: TestClient, **kwargs: Any) -> int:
    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect("/v1/stream", **kwargs):
        pass
    return refused.value.code


def test_stream_sockets(app: FastAPI, client: TestClient, kinds: list[FailureKind]) -> None:
    assert _socket(client, subprotocols=["muxtower", f"bearer.{CANARY}"]) == 4401
    assert kinds == [FailureKind.DEVICE_TOKEN]
    assert _socket(client) == 4401
    assert _socket(client, subprotocols=["muxtower"]) == 4401
    assert kinds == [FailureKind.DEVICE_TOKEN]
    signer = app.state.stream_cookies
    expired = f"cGhvbmU.1000000000.{signer._sig('cGhvbmU.1000000000')}"  # the daemon's own, long expired
    client.cookies.set("muxtower_stream", expired, path="/v1/stream")
    assert _socket(client, headers={"origin": "http://testserver"}) == 4401
    assert kinds == [FailureKind.DEVICE_TOKEN]
    client.cookies.set("muxtower_stream", "cGhvbmU.9999999999.forged", path="/v1/stream")
    assert _socket(client, headers={"origin": "http://testserver"}) == 4401
    assert kinds == [FailureKind.DEVICE_TOKEN] * 2
    client.cookies.clear()
    app.state.origins.websocket_allowed = lambda _origin, _host: False
    assert _socket(client, subprotocols=["muxtower", "bearer.whatever"]) == 4403
    assert kinds == [FailureKind.DEVICE_TOKEN] * 2


def test_a_credential_that_is_not_ascii_is_a_wrong_one_like_any_other(
    client: TestClient, kinds: list[FailureKind]
) -> None:
    res = client.get("/v1/me", headers={"Authorization": "Bearer café".encode("latin-1")})
    assert res.status_code == 401 and res.headers["x-muxtower-auth"] == "invalid-credentials"
    mcp = client.post("/v1/mcp", json={}, headers={"Authorization": "Bearer session.s1.café".encode("latin-1")})
    assert mcp.status_code == 401
    with pytest.raises(WebSocketDisconnect) as refused, client.websocket_connect("/v1/stream?access_token=caf%C3%A9"):
        pass
    assert refused.value.code == 4401
    cookie = "muxtower_stream=cGhvbmU.9999999999.café".encode("latin-1")
    with (
        pytest.raises(WebSocketDisconnect) as forged,
        client.websocket_connect(
            "/v1/stream",
            headers={"origin": "http://testserver", "cookie": cookie},  # type: ignore[dict-item]
        ),
    ):
        pass
    assert forged.value.code == 4401
    assert kinds == [FailureKind.DEVICE_TOKEN, FailureKind.SESSION_TOKEN] + [FailureKind.DEVICE_TOKEN] * 2


def test_a_wrong_node_token_counts(client: TestClient, kinds: list[FailureKind]) -> None:
    with client.websocket_connect("/v1/nodes/link", subprotocols=["muxtower", f"bearer.{CANARY}"]) as ws:
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
    assert closed.value.code == 4401 and kinds == [FailureKind.NODE_TOKEN]


def _raising(app: FastAPI, error: Exception) -> None:
    def route() -> None:
        raise error

    app.add_api_route("/v1/test-refusal", route, methods=["GET"])


@pytest.mark.parametrize(
    ("error", "status", "expected"),
    [
        (Unauthorized("a node said no", NotAGuess.RELAYED), 401, []),
        (Forbidden("a node said no", NotAGuess.RELAYED), 403, []),
        (Unauthorized("nobody marked this"), 401, [FailureKind.OTHER]),
        (Forbidden("nobody marked this"), 403, [FailureKind.OTHER]),
    ],
)
def test_marks_on_domain_errors(
    app: FastAPI, client: TestClient, kinds: list[FailureKind], error: Exception, status: int, expected: list[Mark]
) -> None:
    _raising(app, error)
    res = client.get("/v1/test-refusal")
    assert res.status_code == status and kinds == expected
    assert ("x-muxtower-auth" in res.headers) == (status == 401)


def test_errors_relayed_from_a_node_are_marked() -> None:
    for status in (401, 403):
        relayed = error_of(status, "no")
        assert isinstance(relayed, Unauthorized | Forbidden) and relayed.mark is NotAGuess.RELAYED


def test_an_unclassified_refusal_is_logged_once_per_route_template(
    app: FastAPI, client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    def route(item: str) -> None:
        raise Unauthorized("nobody marked this")

    app.add_api_route("/v1/test-refusal/{item}", route, methods=["GET"])
    with caplog.at_level(logging.WARNING, logger="muxtower"):
        client.get("/v1/test-refusal/first-secret-looking-path")
        client.get("/v1/test-refusal/second")
    told = [r.getMessage() for r in caplog.records if "unclassified" in r.getMessage()]
    assert told == [
        "an unclassified 401/403 on /v1/test-refusal/{item}: counted as a failed credential (security/middleware.py)"
    ]


def test_ten_wrong_tokens_open_an_incident(app: FastAPI, client: TestClient) -> None:
    for _ in range(10):
        client.get("/v1/me", headers={"Authorization": f"Bearer {CANARY}"})
    incident = app.state.incidents.tracker.snapshot(datetime.now(UTC))
    assert incident is not None and incident.attempts == 10
    assert [(a.address, a.kind, a.attempts) for a in incident.addresses] == [("203.0.113.7", "internet", 10)]


def test_no_presented_credential_is_kept_anywhere(
    app: FastAPI, client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        for _ in range(12):
            client.get("/v1/me", headers={"Authorization": f"Bearer {CANARY}"})
            client.post("/v1/pair/claim", json={"code": "CANA-RY23", "device_name": CANARY})
        app.state.incidents.act()
    with app.state.audit.db.connect() as conn:
        dump = "\n".join(conn.iterdump())
    for secret in (CANARY, "CANARY23", "CANA-RY23"):
        assert secret not in dump and secret not in caplog.text
    rows = app.state.inbox.inbox().items
    assert rows and rows[0].security is not None and CANARY not in rows[0].text


def _fill(path: str) -> str:
    return "/".join("x" if part.startswith("{") else part for part in path.split("/"))


PUBLIC = {"/v1/health", "/v1/pair/claim", "/v1/nodes/claim", "/v1/hooks/{name}"}


def test_every_route_refuses_a_wrong_token_as_one_classified_failure(
    app: FastAPI, client: TestClient, kinds: list[FailureKind]
) -> None:
    """The class, not the instance: every route that takes a device token counts a wrong one as `device_token`
    (none as `other`), a missing one as nothing, and none answers 401/403 to a valid token."""
    _, good = app.state.tokens.create("phone")
    walked = 0
    for route, methods in app.openapi()["paths"].items():  # every route in the contract
        if route in PUBLIC or not route.startswith("/v1/"):
            continue
        for method in sorted(m.upper() for m in methods):
            path = _fill(route)
            before = len(kinds)
            wrong = client.request(method, path, headers={"Authorization": f"Bearer {CANARY}"})
            if wrong.status_code in (401, 403):
                assert kinds[before:] in ([FailureKind.DEVICE_TOKEN], [FailureKind.SESSION_TOKEN]), (method, path)
                walked += 1
            else:
                assert kinds[before:] == [], (method, path, wrong.status_code)
            before = len(kinds)
            client.request(method, path)
            assert kinds[before:] == [], ("missing", method, path)
            valid = client.request(method, path, headers={"Authorization": f"Bearer {good}"})
            assert valid.status_code not in (401, 403), (method, path)
    assert walked > 50


def test_is_outermost(make_app: Callable[..., FastAPI]) -> None:
    from muxtower.security.middleware import FailureCounter

    app = make_app()
    assert app.user_middleware[0].cls is FailureCounter
