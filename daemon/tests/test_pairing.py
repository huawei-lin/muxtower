from collections.abc import Callable
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response

from muxtower.auth import pairing
from muxtower.auth.pairing import CODES_PER_HOUR, CODES_PER_MINUTE
from muxtower.auth.ports import CLI_TOKEN_NAME


def test_code_is_single_use_and_mints_own_token(client: TestClient, auth: dict[str, str]) -> None:
    assert client.post("/v1/pair/codes").status_code == 401
    code = client.post("/v1/pair/codes", headers=auth).json()["code"]

    first = client.post("/v1/pair/claim", json={"code": code.lower(), "device_name": "laptop"})
    assert first.status_code == 200
    token = first.json()["token"]
    assert first.json()["device_name"] == "laptop"
    assert client.get("/v1/me", headers={"Authorization": f"Bearer {token}"}).json()["token_name"] == "laptop"

    again = client.post("/v1/pair/claim", json={"code": code, "device_name": "thief"})
    assert again.status_code == 401  # a wrong code is a failed credential: counted by fail2ban


def test_device_names_are_made_unique(client: TestClient, auth: dict[str, str]) -> None:
    names = []
    for _ in range(2):
        code = client.post("/v1/pair/codes", headers=auth).json()["code"]
        names.append(client.post("/v1/pair/claim", json={"code": code, "device_name": "phone"}).json()["device_name"])
    assert names == ["phone-2", "phone-3"]  # "phone" is the fixture's token


def test_list_and_revoke_devices(client: TestClient, auth: dict[str, str]) -> None:
    devices = client.get("/v1/devices", headers=auth).json()
    assert [(d["name"], d["current"]) for d in devices] == [("phone", True)]
    assert client.delete("/v1/devices/phone", headers=auth).status_code == 204
    assert client.get("/v1/devices", headers=auth).status_code == 401


def test_claims_are_rate_limited(client: TestClient) -> None:
    codes = [
        client.post("/v1/pair/claim", json={"code": "WRONG-CODE", "device_name": "x"}).status_code for _ in range(12)
    ]
    assert codes[:10] == [401] * 10 and codes[-1] == 429


def _rows(app: FastAPI) -> tuple[int, int]:
    with app.state.pairing.db.connect() as conn:
        codes = conn.execute("SELECT COUNT(*) FROM pair_codes").fetchone()[0]
        return codes, conn.execute("SELECT COUNT(*) FROM audit_log WHERE action LIKE '%pair%code%'").fetchone()[0]


def _refused(client: TestClient, headers: dict[str, str]) -> Response:
    """Asks until the limit refuses: a set number of times, so a missing limit fails and never loops."""
    answers = [client.post("/v1/pair/codes", headers=headers) for _ in range(CODES_PER_MINUTE + 1)]
    assert answers[-1].status_code == 429
    return answers[-1]


def test_codes_are_rate_limited_per_token(
    app: FastAPI, client: TestClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [1000.0]
    monkeypatch.setattr(pairing, "time", SimpleNamespace(monotonic=lambda: now[0]))
    ask = lambda headers=auth: client.post("/v1/pair/codes", headers=headers)  # noqa: E731
    made = [ask() for _ in range(CODES_PER_MINUTE)]
    assert [r.status_code for r in made] == [200] * CODES_PER_MINUTE
    before = _rows(app)
    refused = ask()
    assert refused.status_code == 429 and 0 < int(refused.headers["Retry-After"]) <= 61
    assert _rows(app) == before  # nothing made, nothing written
    hour, minute = app.state.pairing._codes
    assert len(hour.seen["phone"]) == CODES_PER_MINUTE  # what the minute refused is not counted in the hour
    # What it was given still works, and another device has a limit of its own.
    claimed = client.post("/v1/pair/claim", json={"code": made[0].json()["code"], "device_name": "laptop"})
    assert ask({"Authorization": f"Bearer {claimed.json()['token']}"}).status_code == 200
    now[0] += int(refused.headers["Retry-After"])
    assert ask().status_code == 200
    # A minute at a time, it still ends at the hour's limit.
    answers = []
    for _ in range(CODES_PER_HOUR):
        now[0] += 61
        answers.append(ask())
    assert [r.status_code for r in answers].count(200) == CODES_PER_HOUR - CODES_PER_MINUTE - 1
    assert answers[-1].status_code == 429 and int(answers[-1].headers["Retry-After"]) > 60
    # Nor is what the hour refused counted in the minute: its last is the last one given.
    assert minute.seen["phone"][-1] == hour.seen["phone"][-1] < now[0]
    now[0] += int(answers[-1].headers["Retry-After"])
    assert ask().status_code == 200


def test_the_command_and_the_shared_token_do_not_share_a_limit(make_app: Callable[..., FastAPI]) -> None:
    app = make_app(**{"pairing.mode": "shared", "pairing.shared_token": "shared-secret"})
    client = TestClient(app)
    shared = {"Authorization": "Bearer shared-secret"}
    cli = {"Authorization": f"Bearer {app.state.tokens.extra[CLI_TOKEN_NAME]}"}
    asked = [client.post("/v1/pair/codes", headers=cli).status_code for _ in range(CODES_PER_MINUTE + 1)]
    assert 429 not in asked[:-1] and asked[-1] == 429
    assert client.post("/v1/pair/codes", headers=shared).status_code == 200


def test_the_code_an_allow_makes_is_never_refused(app: FastAPI, client: TestClient, auth: dict[str, str]) -> None:
    waiting = client.post("/v1/pair/requests", json={"device_name": "car"})
    assert waiting.status_code in (200, 201), waiting.text
    _refused(client, auth)
    body = {"id": waiting.json()["id"], "targets": []}
    allowed = client.post("/v1/pair/requests/allow", headers=auth, json=body)
    assert allowed.status_code == 200 and allowed.json()["state"] == "allowed", allowed.text


def test_a_refusal_says_how_long_to_wait(app: FastAPI, client: TestClient, auth: dict[str, str]) -> None:
    refused = _refused(client, auth)
    # What `muxtower pair` prints is the answer's own words (`cli/client.py`).
    wait = refused.headers["Retry-After"]
    assert refused.json()["detail"] == f"too many pairing codes asked for; try again in {wait} s"


def test_the_command_s_asks_for_a_code_are_limited_too(app: FastAPI, client: TestClient, auth: dict[str, str]) -> None:
    code = client.post("/v1/pair/codes", headers=auth).json()["code"]
    client.post("/v1/pair/claim", json={"code": code, "device_name": "laptop"})  # from now on it waits for a device
    cli = {"Authorization": f"Bearer {app.state.tokens.extra[CLI_TOKEN_NAME]}"}
    answers = [client.post("/v1/pair/codes", headers=cli) for _ in range(CODES_PER_MINUTE)]
    assert {r.status_code for r in answers} == {202}
    before, waiting = _rows(app), len(app.state.cli_confirmations.pending())
    assert client.post("/v1/pair/codes", headers=cli).status_code == 429
    assert (_rows(app), len(app.state.cli_confirmations.pending())) == (before, waiting)
    # One it asked for before is made once allowed: allowing is no ask.
    allowed = client.post(f"/v1/confirmations/{answers[0].json()['id']}/allow", headers=auth)
    assert allowed.json()["state"] == "allowed"


def test_shared_mode_hands_out_the_shared_token(make_app: Callable[..., FastAPI]) -> None:
    app = make_app(**{"pairing.mode": "shared", "pairing.shared_token": "shared-secret"})
    client = TestClient(app)
    auth = {"Authorization": "Bearer shared-secret"}
    code = client.post("/v1/pair/codes", headers=auth).json()["code"]
    claimed = client.post("/v1/pair/claim", json={"code": code, "device_name": "phone"}).json()
    assert claimed["token"] == "shared-secret"


def test_rate_limit_uses_the_client_behind_trusted_proxies(make_app: Callable[..., FastAPI]) -> None:
    # TestClient connects from "testclient"; trust it like a reverse proxy on the same host.
    from muxtower.net import ClientAddress

    addr = ClientAddress(["172.16.0.0/12"])

    class Conn:
        def __init__(self, peer: str, xff: str) -> None:
            self.client = type("C", (), {"host": peer})()
            self.headers = {"x-forwarded-for": xff}

    assert addr.of(Conn("172.19.0.3", "203.0.113.9, 172.19.0.2")) == "203.0.113.9"  # type: ignore[arg-type]
    assert addr.of(Conn("198.51.100.7", "203.0.113.9")) == "198.51.100.7"  # type: ignore[arg-type]
