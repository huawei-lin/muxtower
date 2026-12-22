"""The pairing limiters: keyed by an address's /64, in bounded memory. Made-up addresses only."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.auth.limits import Windows
from muxtower.errors import TooManyRequests

T0 = 1000.0


def test_wrong_codes_from_one_64_are_limited_together(app: FastAPI) -> None:
    def claim(address: str) -> int:
        body = {"code": "ABCD-EFGH", "device_name": "laptop"}
        return TestClient(app, client=(address, 50000)).post("/v1/pair/claim", json=body).status_code

    assert [claim(f"2001:db8:0:1::{i:x}") for i in range(1, 13)] == [401] * 10 + [429] * 2
    assert claim("2001:db8:0:2::1") == 401  # the next network


def test_pairing_requests_are_limited_per_64_and_show_the_whole_address(app: FastAPI) -> None:
    app.state.tokens.create("phone")

    def ask(address: str) -> int:
        client = TestClient(app, client=(address, 50000))
        return client.post("/v1/pair/requests", json={"device_name": "laptop"}).status_code

    assert [ask(f"2001:db8::{i}") for i in (1, 2, 3)] == [201, 201, 429]  # two may wait per address
    assert [r.source for r in app.state.pair_requests._requests.values()] == ["2001:db8::1", "2001:db8::2"]


def test_windows_forget_quiet_keys_and_hold_a_cap() -> None:
    windows = Windows(60, 2, cap=100)
    for i in range(1000):
        windows.take(f"key-{i}", T0, "tries")
    assert len(windows.seen) == 100
    windows.take("late", T0 + 120, "tries")
    assert list(windows.seen) == ["late"]


def test_windows_slide() -> None:
    windows = Windows(60, 2)
    windows.take("k", T0, "tries")
    windows.take("k", T0 + 30, "tries")
    with pytest.raises(TooManyRequests) as refused:
        windows.take("k", T0 + 40, "tries")
    assert refused.value.retry_after == 21
    windows.take("k", T0 + 61, "tries")  # the first has left


def test_a_check_leaves_no_empty_window_when_attempts_came_out_of_order() -> None:
    windows = Windows(60, 3)
    windows.take("b", 100.01, "tries")
    windows.take("a", 100.0, "tries")  # read its clock before the other, counted after it
    windows.check("a", 160.005, "tries")
    assert list(windows.seen) == ["b"]
    windows.take("c", 170.0, "tries")
    assert list(windows.seen) == ["c"]


def test_a_minute_of_pairing_attempts_is_not_the_wall_clocks(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    now = [5000.0]
    monkeypatch.setattr("muxtower.auth.pairing.time.monotonic", lambda: now[0])
    claim = {"code": "ABCD-EFGH", "device_name": "laptop"}
    client = TestClient(app, client=("203.0.113.7", 50000))
    assert [client.post("/v1/pair/claim", json=claim).status_code for _ in range(11)] == [401] * 10 + [429]
    now[0] += 61
    assert client.post("/v1/pair/claim", json=claim).status_code == 401
