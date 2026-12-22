"""The client address behind trusted proxies is always an IP, `invalid` or `unknown`: never a forwarded string as
it came (it keys the limiters, shows in a pairing request, and counts in an incident). Made-up addresses only."""

from datetime import UTC, datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.requests import HTTPConnection

from muxtower.net import ClientAddress, normal
from muxtower.security.models import AddressKind

GARBAGE = "<b>pay here</b>"


def conn(peer: str | None, forwarded: str | None = None) -> HTTPConnection:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded is not None else []
    scope = {"type": "http", "headers": headers, "client": (peer, 1234) if peer else None}
    return HTTPConnection(scope)


def test_a_hop_that_is_no_ip_is_invalid_and_others_are_normalised() -> None:
    addresses = ClientAddress(["127.0.0.1/32", "::1/128"])
    assert addresses.of(conn("127.0.0.1", GARBAGE)) == "invalid"
    assert addresses.of(conn("127.0.0.1", f"203.0.113.5, {GARBAGE}")) == "invalid"  # the rightmost untrusted hop
    assert addresses.of(conn("127.0.0.1", "::ffff:203.0.113.5")) == "203.0.113.5"
    assert addresses.of(conn("127.0.0.1", "198.51.100.2, 127.0.0.1")) == "198.51.100.2"
    assert addresses.of(conn("198.51.100.9", "203.0.113.5")) == "198.51.100.9"  # not a trusted peer: header ignored
    assert addresses.of(conn(None)) == "unknown"
    assert normal("2001:db8::1") == "2001:db8::1" and normal("") == "invalid"


@pytest.fixture
def proxied(app: FastAPI) -> TestClient:
    return TestClient(app, client=("127.0.0.1", 50000), headers={"X-Forwarded-For": GARBAGE})


def test_a_garbage_forwarded_address_is_invalid_in_the_incident(app: FastAPI, proxied: TestClient) -> None:
    for _ in range(10):
        proxied.get("/v1/me", headers={"Authorization": "Bearer wrong"})
    incident = app.state.incidents.tracker.snapshot(datetime.now(UTC))
    assert incident is not None
    assert [(a.address, a.kind, a.via_proxy) for a in incident.addresses] == [("invalid", AddressKind.INVALID, True)]


def test_a_garbage_forwarded_address_is_invalid_for_the_pairing_limiter_and_requests(
    app: FastAPI, proxied: TestClient
) -> None:
    proxied.post("/v1/pair/claim", json={"code": "ABCD-EFGH", "device_name": "laptop"})
    assert list(app.state.pairing._attempts.seen) == ["invalid"]
    app.state.tokens.create("phone")  # a device that could allow a request
    made = proxied.post("/v1/pair/requests", json={"device_name": "laptop"})
    assert made.status_code == 201, made.text
    assert [r.source for r in app.state.pair_requests._requests.values()] == ["invalid"]
