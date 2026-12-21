"""Pairing by request (`auth/requests.py`): a device that is not paired asks, a paired one allows."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.auth.request_source import CAUTIONS, OwnAddresses, SourceKind, assigned, classify
from muxtower.auth.requests import PairRequests

CAR = ("203.0.113.7", 40000)  # documentation addresses only
OTHER = ("198.51.100.9", 40000)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2030, 1, 2, 3, 4, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def clock(app: FastAPI) -> Clock:
    c = Clock()
    app.state.pair_requests.clock = c
    app.state.own_addresses = OwnAddresses(read=lambda: {"192.0.2.10"})
    return c


def audit_rows(app: FastAPI) -> list[dict[str, str | None]]:
    with app.state.audit.db.connect() as conn:
        return [dict(r) for r in conn.execute("SELECT actor, action, detail FROM audit_log").fetchall()]


def told(app: FastAPI) -> list[str]:
    return [item.text for item in app.state.inbox.inbox().items]


def car(app: FastAPI, client: tuple[str, int] = CAR) -> TestClient:
    return TestClient(app, client=client)


def ask(app: FastAPI, name: str = "Car Chrome", client: tuple[str, int] = CAR) -> dict[str, str]:
    made = car(app, client).post("/v1/pair/requests", json={"device_name": name})
    assert made.status_code == 201, made.text
    body: dict[str, str] = made.json()
    return body


def poll(app: FastAPI, made: dict[str, str], key: str | None = None) -> object:
    return car(app).post("/v1/pair/requests/status", json={"id": made["id"], "waiter_key": key or made["waiter_key"]})


def by_qr(made: dict[str, str]) -> dict[str, str]:
    return {"id": made["id"], "approve_secret": made["approve_secret"]}


def test_allowed_request_hands_codes_that_pair_every_daemon(
    app: FastAPI, client: TestClient, auth: dict[str, str], clock: Clock
) -> None:
    made = ask(app)
    assert len(made["match_code"]) == 4 and made["match_code"].isdigit()
    assert poll(app, made).json()["state"] == "pending"  # type: ignore[attr-defined]

    seen = client.post("/v1/pair/requests/find", json=by_qr(made), headers=auth).json()
    assert (seen["device_name"], seen["match_code"], seen["source"]) == ("Car Chrome", made["match_code"], CAR[0])
    assert seen["source_kind"] == "internet" and seen["caution"] == CAUTIONS[SourceKind.INTERNET]

    others = [{"url": "https://two.example", "name": "two", "code": "ABCD-EFGH"}]
    allowed = client.post("/v1/pair/requests/allow", json={"id": made["id"], "targets": others}, headers=auth)
    assert allowed.status_code == 200 and allowed.json()["state"] == "allowed"

    answer = poll(app, made).json()  # type: ignore[attr-defined]
    assert answer["state"] == "allowed" and answer["device_name"] == "Car Chrome"
    own, two = answer["targets"]
    assert own["url"] is None and two == others[0]
    claimed = car(app).post("/v1/pair/claim", json={"code": own["code"], "device_name": answer["device_name"]})
    assert claimed.status_code == 200
    token = claimed.json()["token"]
    assert client.get("/v1/me", headers={"Authorization": f"Bearer {token}"}).json()["token_name"] == "Car Chrome"

    actions = [(r["actor"], r["action"]) for r in audit_rows(app)]
    assert ("phone", "allowed pair request") in actions and ("Car Chrome", "paired") in actions
    paired = next(r for r in audit_rows(app) if r["action"] == "paired")
    assert paired["detail"] is None  # made by the allowing device, never "via CLI"
    assert any("'Car Chrome' was allowed to pair with 2 daemons by phone" in t for t in told(app))
    assert app.state.pairing_latch.closed


def test_the_answer_is_given_again_for_two_minutes_after_it_was_read(
    app: FastAPI, client: TestClient, auth: dict[str, str], clock: Clock
) -> None:
    made = ask(app)
    client.post("/v1/pair/requests/allow", json={"id": made["id"]}, headers=auth)
    clock.advance(200)
    assert poll(app, made).status_code == 200  # type: ignore[attr-defined]
    clock.advance(90)
    assert poll(app, made).json()["targets"]  # type: ignore[attr-defined]
    clock.advance(20)  # 300 s since Allow: the unread limit ends it before the read's hold would
    assert poll(app, made).status_code == 404  # type: ignore[attr-defined]


def test_an_answer_never_read_is_dropped_five_minutes_after_allow(
    app: FastAPI, client: TestClient, auth: dict[str, str], clock: Clock
) -> None:
    made = ask(app)
    clock.advance(280)
    client.post("/v1/pair/requests/allow", json={"id": made["id"]}, headers=auth)
    clock.advance(299)
    assert poll(app, made).status_code == 200  # type: ignore[attr-defined]
    clock.advance(120)
    assert poll(app, made).status_code == 404  # type: ignore[attr-defined]


def test_pending_requests_expire_after_five_minutes(app: FastAPI, client: TestClient, auth: dict[str, str],
                                                    clock: Clock) -> None:  # fmt: skip
    made = ask(app)
    clock.advance(301)
    assert poll(app, made).status_code == 404  # type: ignore[attr-defined]
    assert client.post("/v1/pair/requests/find", json=by_qr(made), headers=auth).status_code == 404
    assert client.post("/v1/pair/requests/allow", json={"id": made["id"]}, headers=auth).status_code == 404


def test_find_by_short_code(app: FastAPI, client: TestClient, auth: dict[str, str], clock: Clock) -> None:
    made = ask(app)
    typed = made["short_code"].lower().replace("-", " ")
    assert client.post("/v1/pair/requests/find", json={"short_code": typed}, headers=auth).json()["id"] == made["id"]
    wrong = client.post("/v1/pair/requests/find", json={"short_code": "AAAA-AAAA"}, headers=auth)
    assert wrong.status_code == 404
    both = client.post("/v1/pair/requests/find", json={**by_qr(made), "short_code": typed}, headers=auth)
    assert both.status_code == 422
    half = client.post("/v1/pair/requests/find", json={"id": made["id"]}, headers=auth)
    assert half.status_code == 422


def test_wrong_secret_finds_nothing(app: FastAPI, client: TestClient, auth: dict[str, str], clock: Clock) -> None:
    made = ask(app)
    guess = {"id": made["id"], "approve_secret": made["waiter_key"]}
    assert client.post("/v1/pair/requests/find", json=guess, headers=auth).status_code == 404


def test_denied_is_told_once(app: FastAPI, client: TestClient, auth: dict[str, str], clock: Clock) -> None:
    made = ask(app)
    assert client.post("/v1/pair/requests/deny", json={"id": made["id"]}, headers=auth).json()["state"] == "denied"
    assert poll(app, made).json() == {  # type: ignore[attr-defined]
        "state": "denied", "expires_at": poll_expiry(made), "match_code": made["match_code"],
        "device_name": "Car Chrome", "targets": None,
    }  # fmt: skip
    assert poll(app, made).status_code == 404  # type: ignore[attr-defined]
    assert client.post("/v1/pair/requests/allow", json={"id": made["id"]}, headers=auth).status_code == 404


def poll_expiry(made: dict[str, str]) -> str:
    return made["expires_at"]


def test_decided_once(app: FastAPI, client: TestClient, auth: dict[str, str], clock: Clock) -> None:
    made = ask(app)
    assert client.post("/v1/pair/requests/allow", json={"id": made["id"]}, headers=auth).status_code == 200
    assert client.post("/v1/pair/requests/allow", json={"id": made["id"]}, headers=auth).status_code == 409
    assert client.post("/v1/pair/requests/deny", json={"id": made["id"]}, headers=auth).status_code == 409
    assert client.post("/v1/pair/requests/find", json=by_qr(made), headers=auth).status_code == 404


def test_the_qr_alone_reads_and_decides_nothing(app: FastAPI, client: TestClient, auth: dict[str, str],
                                                clock: Clock) -> None:  # fmt: skip
    made = ask(app)
    surfed = poll(app, made, key=made["approve_secret"])  # the QR's secret is not the waiter's key
    assert surfed.status_code == 401 and surfed.headers["x-muxtower-auth"]  # type: ignore[attr-defined]
    for route in ("find", "allow", "deny"):
        body = by_qr(made) if route == "find" else {"id": made["id"]}
        assert client.post(f"/v1/pair/requests/{route}", json=body).status_code == 401  # no device token
    unknown = car(app).post("/v1/pair/requests/status", json={"id": "nothing-here", "waiter_key": "x" * 43})
    assert unknown.status_code == 404  # a stale page, never counted as guessing


def test_the_command_token_never_sees_or_decides(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    app.state.tokens.create("phone")
    cli = {"Authorization": f"Bearer {app.state.tokens.extra[CLI_TOKEN_NAME]}"}
    made = ask(app)
    client = TestClient(app)
    for route in ("find", "allow", "deny"):
        body = by_qr(made) if route == "find" else {"id": made["id"]}
        assert client.post(f"/v1/pair/requests/{route}", json=body, headers=cli).status_code == 409
    assert poll(app, made).json()["state"] == "pending"  # type: ignore[attr-defined]


def test_nothing_to_allow_it_without_a_paired_device(app: FastAPI) -> None:
    refused = car(app).post("/v1/pair/requests", json={"device_name": "Car Chrome"})
    assert refused.status_code == 409 and "muxtower pair" in refused.json()["detail"]


def test_turned_off(make_app: Callable[..., FastAPI]) -> None:
    app = make_app(**{"pairing.requests": False})
    app.state.tokens.create("phone")
    assert car(app).post("/v1/pair/requests", json={"device_name": "Car Chrome"}).status_code == 409


@pytest.mark.parametrize("value", ["maybe", 2, ["x"]])
def test_a_bad_switch_turns_it_off_logged(make_app: Callable[..., FastAPI], value: object,
                                          caplog: pytest.LogCaptureFixture) -> None:  # fmt: skip
    with caplog.at_level(logging.WARNING):
        app = make_app(**{"pairing.requests": value})
    assert "pairing by request is off" in caplog.text
    app.state.tokens.create("phone")
    assert car(app).post("/v1/pair/requests", json={"device_name": "Car Chrome"}).status_code == 409


def test_the_switch_reads_words(make_app: Callable[..., FastAPI]) -> None:
    assert make_app(**{"pairing.requests": "off"}).state.pair_requests.enabled is False
    assert make_app(**{"pairing.requests": "yes"}).state.pair_requests.enabled is True


def test_creates_are_limited_per_address(app: FastAPI, client: TestClient, auth: dict[str, str],
                                         clock: Clock) -> None:  # fmt: skip
    for _ in range(2):
        ask(app)
    full = car(app).post("/v1/pair/requests", json={"device_name": "Car Chrome"})
    assert full.status_code == 429 and full.headers["retry-after"]  # at most 2 pending per address
    clock.advance(301)  # those two expired
    for _ in range(2):  # denied at once, so none waits: only the window counts now
        client.post("/v1/pair/requests/deny", json={"id": ask(app)["id"]}, headers=auth)
    sixth = car(app).post("/v1/pair/requests", json={"device_name": "Car Chrome"})
    assert sixth.status_code == 429  # 5 creates per 10 minutes, the refused one counted
    ask(app, client=OTHER)  # another address has its own
    clock.advance(300)  # the first three left the window
    ask(app)


def test_pending_requests_are_capped_with_room_kept_off_the_internet(
    app: FastAPI, auth: dict[str, str], clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    for n in range(7):
        ask(app, client=(f"203.0.113.{n + 10}", 1))
    with caplog.at_level(logging.WARNING):
        for n in range(2):
            refused = car(app, (f"203.0.113.{n + 90}", 1)).post("/v1/pair/requests", json={"device_name": "x"})
            assert refused.status_code == 429
    assert caplog.text.count("at their cap") == 1  # once, not per request
    for n in range(3):
        ask(app, client=(f"192.168.1.{n + 10}", 1))  # a private network still has room
    assert car(app, ("192.168.1.99", 1)).post("/v1/pair/requests", json={"device_name": "x"}).status_code == 429


def test_polls_are_limited_per_client(app: FastAPI, auth: dict[str, str], clock: Clock) -> None:
    made = ask(app)
    answers = [poll(app, made).status_code for _ in range(121)]  # type: ignore[attr-defined]
    assert answers[:120] == [200] * 120 and answers[-1] == 429


def test_finds_are_limited_per_device(app: FastAPI, client: TestClient, auth: dict[str, str], clock: Clock) -> None:
    ask(app)
    codes = [
        client.post("/v1/pair/requests/find", json={"short_code": "AAAA-AAAA"}, headers=auth).status_code
        for _ in range(11)
    ]
    assert codes[:10] == [404] * 10 and codes[-1] == 429


def test_made_on_this_machine_says_so(app: FastAPI, client: TestClient, auth: dict[str, str], clock: Clock) -> None:
    made = ask(app, client=("127.0.0.1", 50000))  # no trusted X-Forwarded-For: the daemon's own machine
    seen = client.post("/v1/pair/requests/find", json=by_qr(made), headers=auth).json()
    assert seen["source_kind"] == "this_machine"
    assert seen["caution"] == (
        "Made on the computer muxtower runs on: an agent there could have made it. "
        "Allow only if you are at that computer."
    )


def test_internet_source_from_a_documentation_address(app: FastAPI, client: TestClient, auth: dict[str, str],
                                                       clock: Clock) -> None:  # fmt: skip
    made = ask(app, client=("203.0.113.40", 50000))
    assert client.post("/v1/pair/requests/find", json=by_qr(made), headers=auth).json()["source_kind"] == "internet"


def test_forwarded_for_only_from_a_trusted_proxy(app: FastAPI, client: TestClient, auth: dict[str, str],
                                                 clock: Clock, caplog: pytest.LogCaptureFixture) -> None:  # fmt: skip
    proxied = car(app, ("127.0.0.1", 1)).post(
        "/v1/pair/requests", json={"device_name": "Car Chrome"}, headers={"X-Forwarded-For": "203.0.113.50"}
    )
    seen = client.post("/v1/pair/requests/find", json=by_qr(proxied.json()), headers=auth).json()
    assert (seen["source"], seen["source_kind"]) == ("203.0.113.50", "internet")
    spoofed = car(app, ("198.51.100.20", 1)).post(
        "/v1/pair/requests", json={"device_name": "Car Chrome"}, headers={"X-Forwarded-For": "127.0.0.1"}
    )
    assert client.post("/v1/pair/requests/find", json=by_qr(spoofed.json()), headers=auth).json()["source"] == (
        "198.51.100.20"
    )
    with caplog.at_level(logging.WARNING):
        for _ in range(2):
            car(app, ("127.0.0.1", 2)).post("/v1/pair/requests", json={"device_name": "Car Chrome"})
    assert caplog.text.count("with no X-Forwarded-For") == 1  # once, then quiet for ten minutes


def test_device_names_drop_format_characters(app: FastAPI, client: TestClient, auth: dict[str, str],
                                             clock: Clock) -> None:  # fmt: skip
    made = ask(app, name="Car\u202e\u200b  Chrome")
    assert client.post("/v1/pair/requests/find", json=by_qr(made), headers=auth).json()["device_name"] == "Car Chrome"
    for bad in ("Car\x1bChrome", "\u200b\u202e", "x" * 61):
        assert car(app).post("/v1/pair/requests", json={"device_name": bad}).status_code == 422


def test_the_allowing_device_may_rename_it(app: FastAPI, client: TestClient, auth: dict[str, str],
                                           clock: Clock) -> None:  # fmt: skip
    made = ask(app)
    body = {"id": made["id"], "device_name": "Family car"}
    assert client.post("/v1/pair/requests/allow", json=body, headers=auth).json()["device_name"] == "Family car"
    assert poll(app, made).json()["device_name"] == "Family car"  # type: ignore[attr-defined]


def test_targets_are_checked(app: FastAPI, client: TestClient, auth: dict[str, str], clock: Clock) -> None:
    made = ask(app)
    many = [{"url": f"https://d{n}.example", "code": "ABCD-EFGH"} for n in range(32)]
    assert (
        client.post("/v1/pair/requests/allow", json={"id": made["id"], "targets": many}, headers=auth).status_code
        == 422
    )
    for url in ("ftp://d.example", "https://user:pw@d.example", "https://d.example/?c=1", "javascript:alert(1)"):
        bad = [{"url": url, "code": "ABCD-EFGH"}]
        assert client.post("/v1/pair/requests/allow", json={"id": made["id"], "targets": bad},
                           headers=auth).status_code == 422  # fmt: skip
    no_url = [{"code": "ABCD-EFGH"}]
    assert client.post("/v1/pair/requests/allow", json={"id": made["id"], "targets": no_url},
                       headers=auth).status_code == 400  # fmt: skip
    assert poll(app, made).json()["state"] == "pending"  # type: ignore[attr-defined]


def test_a_restart_forgets_every_request(make_app: Callable[..., FastAPI]) -> None:
    first = make_app()
    first.state.tokens.create("phone")
    made = ask(first)
    again = make_app()  # the same state folder
    assert poll(again, made).status_code == 404  # type: ignore[attr-defined]


def test_no_secret_reaches_a_log_line_or_the_audit(app: FastAPI, client: TestClient, auth: dict[str, str],
                                                   clock: Clock, caplog: pytest.LogCaptureFixture) -> None:  # fmt: skip
    caplog.set_level(logging.DEBUG)
    made = ask(app)
    oversized = "K" * 5000
    assert (
        car(app).post("/v1/pair/requests/status", json={"id": made["id"], "waiter_key": oversized}).status_code == 422
    )
    poll(app, made, key="W" * 43)
    client.post("/v1/pair/requests/find", json=by_qr(made), headers=auth)
    client.post("/v1/pair/requests/find", json={"short_code": made["short_code"]}, headers=auth)
    others = [{"url": "https://two.example", "code": "ZXCV-BNMQ"}]
    client.post("/v1/pair/requests/allow", json={"id": made["id"], "targets": others}, headers=auth)
    codes = [t["code"] for t in poll(app, made).json()["targets"]]  # type: ignore[attr-defined]
    logged = "\n".join(r.getMessage() for r in caplog.records)
    audited = repr(audit_rows(app))
    inbox = repr(told(app))
    secrets = [made["id"], made["approve_secret"], made["waiter_key"], made["short_code"], oversized, "W" * 43, *codes]
    for secret in secrets:
        assert secret not in logged and secret not in audited and secret not in inbox


def test_classify() -> None:
    own = {"192.0.2.10", "100.101.102.103"}
    assert classify("127.0.0.1", own) is SourceKind.THIS_MACHINE
    assert classify("::1", own) is SourceKind.THIS_MACHINE
    assert classify("::ffff:127.0.0.1", own) is SourceKind.THIS_MACHINE
    assert classify("unknown", own) is SourceKind.THIS_MACHINE  # a Unix socket's peer
    assert classify("192.0.2.10", own) is SourceKind.THIS_MACHINE
    assert classify("100.101.102.103", own) is SourceKind.THIS_MACHINE  # its own tailnet address
    assert classify("192.168.1.5", own, local="192.168.1.5") is SourceKind.THIS_MACHINE
    assert classify("192.168.1.5", own, local="192.168.1.2") is SourceKind.PRIVATE
    assert classify("fd12:3456::1", own) is SourceKind.PRIVATE
    assert classify("100.64.1.2", own) is SourceKind.TAILNET
    assert classify("fd7a:115c:a1e0::1", own) is SourceKind.TAILNET
    assert classify("203.0.113.5", own) is SourceKind.INTERNET
    assert classify("2001:db8::1", own) is SourceKind.INTERNET


def test_own_addresses_from_interface_listings() -> None:
    ip = "1: lo: <LOOPBACK>\n    inet 127.0.0.1/8 scope host lo\n2: eth0: <UP>\n    inet 192.0.2.10/24 brd x\n" \
         "    inet6 fe80::1%eth0/64 scope link\n"  # fmt: skip
    assert assigned(ip) == {"127.0.0.1", "192.0.2.10", "fe80::1"}
    darwin = "en0: flags=8863\n\tinet 192.0.2.11 netmask 0xffffff00\n\tinet6 fe80::2%en0 prefixlen 64\n"
    assert assigned(darwin) == {"192.0.2.11", "fe80::2"}


def test_own_addresses_are_read_again_once_a_minute() -> None:
    reads: list[int] = []
    now = [0.0]
    own = OwnAddresses(read=lambda: reads.append(1) or {"192.0.2.10"}, clock=lambda: now[0])
    assert own() == {"192.0.2.10"} and own() == {"192.0.2.10"} and len(reads) == 1
    now[0] = 61
    own()
    assert len(reads) == 2


def test_store_sweeps_and_keeps_secrets_hashed() -> None:
    clock = Clock()
    store = PairRequests(True, lambda: True, lambda _d: "ABCD-EFGH", "box", clock)
    made = store.create("Car Chrome", "203.0.113.7", SourceKind.INTERNET)
    kept = repr(store._requests)
    assert made.approve_secret not in kept and made.waiter_key not in kept and made.short_code not in kept
    clock.advance(301)
    store._sweep(clock())
    assert not store._requests
