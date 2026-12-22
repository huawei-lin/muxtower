"""The security history API (a device's token only) and the Todo item an incident keeps; a hub told of its nodes'
incidents. Made-up addresses and names."""

import asyncio
import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.nodes.session import LinkSession
from muxtower.security.models import AddressKind, FailureKind
from muxtower.security.tracker import Address, Tracker

PEER = ("203.0.113.7", 50000)


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app, client=PEER)


def _incident(app: FastAPI, client: TestClient, n: int = 12) -> None:
    for _ in range(n):
        client.get("/v1/me", headers={"Authorization": "Bearer wrong"})
    app.state.incidents.act()


def test_incidents_and_events_for_a_device(app: FastAPI, client: TestClient, auth: dict[str, str]) -> None:
    _incident(app, client)
    listed = client.get("/v1/security/incidents", headers=auth)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["next_before"] is None and len(body["incidents"]) == 1
    incident = body["incidents"][0]
    assert incident["state"] == "open" and incident["attempts"] == 12 and incident["attempts_last_hour"] == 12
    assert incident["addresses"][0]["address"] == "203.0.113.7" and incident["addresses"][0]["kind"] == "internet"
    assert incident["by_kind"] == [{"kind": "device_token", "attempts": 12}]
    one = client.get(f"/v1/security/incidents/{incident['incident_id']}", headers=auth)
    assert one.status_code == 200 and one.json()["attempts"] == 12
    assert client.get("/v1/security/incidents/999", headers=auth).status_code == 404
    events = client.get("/v1/security/events", headers=auth).json()["events"]
    assert [(e["action"], e["incident_id"]) for e in events][:1] == [("security-incident-open", 1)]
    todo = client.get("/v1/inbox", headers=auth).json()["items"]
    assert len(todo) == 1 and todo[0]["security"]["incident_id"] == 1 and todo[0]["security"]["daemon"] is None
    assert todo[0]["text"].startswith("Failed sign-ins on ")


def test_paging(app: FastAPI, client: TestClient, auth: dict[str, str]) -> None:
    for i in range(5):
        app.state.audit.record(f"device-{i}", "paired")
    first = client.get("/v1/security/events?limit=2", headers=auth).json()
    assert [e["actor"] for e in first["events"]] == ["device-4", "device-3"]
    second = client.get(f"/v1/security/events?limit=2&before={first['next_before']}", headers=auth).json()
    assert [e["actor"] for e in second["events"]] == ["device-2", "device-1"]
    assert client.get("/v1/security/incidents?limit=0", headers=auth).status_code == 422


def test_the_commands_token_gets_409_and_a_wrong_one_401(app: FastAPI, client: TestClient) -> None:
    _, token = app.state.tokens.create("spare")
    app.state.tokens.repo.remove("spare")
    app.state.tokens.extra[CLI_TOKEN_NAME] = token
    for path in ("/v1/security/incidents", "/v1/security/incidents/1", "/v1/security/events"):
        assert client.get(path, headers={"Authorization": f"Bearer {token}"}).status_code == 409
        wrong = client.get(path, headers={"Authorization": "Bearer wrong"})
        assert wrong.status_code == 401 and wrong.headers["x-muxtower-auth"] == "invalid-credentials"
    assert app.state.incidents.tracker.counted == 3


def test_a_wrong_waiter_key_counts(app: FastAPI, client: TestClient) -> None:
    app.state.tokens.create("phone")
    made = client.post("/v1/pair/requests", json={"device_name": "laptop"}).json()
    res = client.post("/v1/pair/requests/status", json={"id": made["id"], "waiter_key": "x" * 43})
    assert res.status_code == 401 and app.state.incidents.tracker.counted == 1
    ok = client.post("/v1/pair/requests/status", json={"id": made["id"], "waiter_key": made["waiter_key"]})
    assert ok.status_code == 200 and app.state.incidents.tracker.counted == 1


def _node_told(n: int, incident_id: int = 5, addresses: int = 1) -> list[dict[str, Any]]:
    tracker = Tracker()
    at = datetime.now(UTC)
    for i in range(n):
        address = Address(f"198.51.100.{4 + i % addresses}", AddressKind.INTERNET)
        tracker.failed(FailureKind.PAIR_CODE, address, at)
    snap = tracker.snapshot(at)
    assert snap is not None
    return [snap.model_copy(update={"incident_id": incident_id}).model_dump(mode="json")]


def test_a_hub_tells_the_owner_of_a_nodes_incident_once_per_step(app: FastAPI, auth: dict[str, str]) -> None:
    pushes: list[tuple[str, str, int]] = []
    app.state.push.notify_inbox = lambda title, body, item: pushes.append((title, body, item)) or 1

    async def hear(told: list[dict[str, Any]]) -> None:
        app.state.nodes.on_event("build-box", "security", told)  # on the event loop, told in a thread
        for _ in range(100):
            await asyncio.sleep(0.02)
            if not [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]:
                return

    asyncio.run(hear(_node_told(10)))
    asyncio.run(hear(_node_told(10)))  # a reconnect: the same again
    asyncio.run(hear(_node_told(100)))
    asyncio.run(hear([{"not": "an incident"}]))  # ignored, logged
    assert [p[1] for p in pushes] == [
        "10 failed attempts within 10 minutes from 1 address. muxtower blocks nothing.",
        "Now 100 failed attempts from 1 address.",
    ]
    assert all(p[0] == "Failed sign-ins on build-box" for p in pushes)
    items = TestClient(app).get("/v1/inbox", headers=auth).json()["items"]
    assert len(items) == 1 and items[0]["security"]["daemon"] == "build-box"


def test_a_nodes_summary_is_kept_to_eight_addresses_on_the_hub(app: FastAPI, auth: dict[str, str]) -> None:
    app.state.push.notify_inbox = lambda title, body, item: 1
    told = _node_told(24, addresses=12)
    assert len(told[0]["addresses"]) == 12  # a node that sends more than a summary holds

    async def hear() -> None:
        app.state.nodes.on_event("build-box", "security", told)
        for _ in range(100):
            await asyncio.sleep(0.02)
            if not [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]:
                return

    asyncio.run(hear())
    items = TestClient(app).get("/v1/inbox", headers=auth).json()["items"]
    assert len(items) == 1 and len(items[0]["security"]["addresses"]) == 8
    assert items[0]["security"]["addresses_distinct"] == 12


def test_a_node_sends_its_incidents_on_every_link_and_when_they_change(app: FastAPI, client: TestClient) -> None:
    sent: list[str] = []

    async def send(frame: str) -> None:
        sent.append(frame)

    link = SimpleNamespace(api=SimpleNamespace(incidents=app.state.incidents), ws=SimpleNamespace(send=send))

    async def run_a_while() -> None:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(LinkSession.security(link), 0.3)  # type: ignore[arg-type]

    asyncio.run(run_a_while())
    assert sent == ['{"event": "security", "data": []}']  # on every link, even with nothing to tell
    _incident(app, client)
    asyncio.run(run_a_while())
    told = json.loads(sent[-1])
    assert told["event"] == "security" and told["data"][0]["attempts"] == 12
