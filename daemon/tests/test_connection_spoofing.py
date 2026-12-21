"""What a request says about its path changes a label and nothing else. Made-up addresses and names."""

import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import muxtower
from muxtower.connection.registry import HINTS
from tests.connection_fakes import NAME, FakeTailscale, serving

# Every header the labels read but X-Forwarded-For, which `net.ClientAddress` reads by a rule of its own.
FORGED = {h: "203.0.113.99" for hint in HINTS for h in hint.headers if h != "x-forwarded-for"}
SRC = Path(muxtower.__file__).parent


def test_nothing_that_decides_reads_the_labels() -> None:
    may = {"app.py", "serving.py"}
    found = [
        str(file.relative_to(SRC))
        for file in SRC.rglob("*.py")
        if file.relative_to(SRC).parts[0] != "connection"
        and re.search(r"muxtower\.connection\b|state\.connection\b", file.read_text())
    ]
    assert set(found) <= may


@pytest.mark.parametrize("peer", ["127.0.0.1", "203.0.113.7"])
def test_limits_pairing_and_incidents_do_not_move(app: FastAPI, peer: str) -> None:
    app.state.tokens.create("phone")
    app.state.connection.tailscale = FakeTailscale()
    seen = []
    for headers in ({}, FORGED):
        client = TestClient(app, client=(peer, 50000), headers={**headers, "Host": NAME})
        app.state.pairing._attempts.clear()
        app.state.pair_requests._requests.clear()
        client.post("/v1/pair/claim", json={"code": "ABCD-EFGH", "device_name": "laptop"})
        assert client.post("/v1/pair/requests", json={"device_name": "laptop"}).status_code == 201
        for _ in range(10):
            client.get("/v1/me", headers={"Authorization": "Bearer wrong"})
        incident = app.state.incidents.tracker.snapshot(datetime.now(UTC))
        seen.append((
            list(app.state.pairing._attempts),
            [(r.source, r.kind) for r in app.state.pair_requests._requests.values()],
            {(a.address, a.kind, a.via_proxy) for a in incident.addresses},
        ))  # fmt: skip
    assert seen[0] == seen[1] and seen[0][0] == [peer]


def test_a_proxy_passing_a_forged_tailnet_login_is_never_private(app: FastAPI, auth: dict[str, str]) -> None:
    """nginx on this machine passes a visitor's own headers and Host on, while Tailscale serves without Funnel."""
    app.state.connection.tailscale = FakeTailscale(serving(funnel=False))
    client = TestClient(app, client=("127.0.0.1", 50000))
    forged = {"Tailscale-User-Login": "someone@example.com", "Host": NAME}
    path = client.get("/v1/connection", headers={**auth, **forged}).json()
    assert (path["kind"], path["reach"], path["reported"]) == ("tailscale", "unknown", True)
    # What the tailnet serves is the same with or without them: the app goes by its own address.
    assert path["tailnet"] == client.get("/v1/connection", headers=auth).json()["tailnet"]


def test_forged_headers_neither_open_nor_steer_the_turn_off(app: FastAPI, auth: dict[str, str]) -> None:
    fake = FakeTailscale(serving(funnel=False))
    app.state.connection.tailscale, app.state.connection.wait = fake, 0
    client = TestClient(app, client=("127.0.0.1", 50000))
    asked = {"json": {"url": f"https://{NAME}"}, "headers": {**auth, **FORGED, "Host": NAME}}
    assert client.post("/v1/connection/funnel/off", **asked).status_code == 409 and fake.served == []
    fake.config = serving()
    assert client.post("/v1/connection/funnel/off", **asked).status_code == 202
    app.state.connection.running.join(10)
    assert fake.served == [(443, "http://127.0.0.1:8731")]
