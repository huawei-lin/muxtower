"""What a request says about its path changes a label and nothing else. Made-up addresses and names."""

import ast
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


LABELS = "muxtower.connection"


def imported(source: str, package: str) -> set[str]:
    """Every module a file in `package` could load by an import: `import`, `from … import` (each name may be a module
    of its own, a relative one resolved) and importlib's calls. A name only known when it runs is "?"."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            up = package.split(".")[: len(package.split(".")) - node.level + 1] if node.level else []
            module = ".".join([*up, *([node.module] if node.module else [])])
            found |= {module, *(f"{module}.{a.name}" for a in node.names)}
        elif isinstance(node, ast.Call):
            called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if called in ("import_module", "__import__"):
                named = node.args[0] if node.args else None
                text = named.value if isinstance(named, ast.Constant) and isinstance(named.value, str) else "?"
                found.add(f"{package}{text}" if text.startswith(".") else text)
    return found


def reads_labels(source: str, package: str) -> bool:
    if re.search(r"muxtower\.connection\b|state\.connection\b", source):
        return True
    return any(m == "?" or m == LABELS or m.startswith(f"{LABELS}.") for m in imported(source, package))


def test_nothing_that_decides_reads_the_labels() -> None:
    may = {"app.py", "serving.py"}
    files = [f.relative_to(SRC) for f in SRC.rglob("*.py") if f.relative_to(SRC).parts[0] != "connection"]
    found = {str(f) for f in files if reads_labels((SRC / f).read_text(), ".".join(["muxtower", *f.parent.parts]))}
    assert found == may


@pytest.mark.parametrize(
    "source",
    [
        "import muxtower.connection.classify",
        "from muxtower import connection",
        "from muxtower import (\n    auth,\n    connection as c,\n)",
        "from .. import connection",
        "from ..connection import classify",
        "from ..connection.classify import classify",
        "import importlib\nimportlib.import_module('muxtower.connection')",
        "from importlib import import_module\nimport_module('.' + 'connection', 'muxtower')",
        "__import__(name)",
    ],
)
def test_the_fence_sees_every_way_in(source: str) -> None:
    assert reads_labels(source, "muxtower.auth")


@pytest.mark.parametrize(
    "source", ["from muxtower.cli.setup import connection", "from . import connection", "import sqlite3"]
)
def test_the_fence_lets_other_names_be(source: str) -> None:
    assert not reads_labels(source, "muxtower.cli.setup")


@pytest.mark.parametrize("peer", ["127.0.0.1", "203.0.113.7"])
def test_limits_pairing_and_incidents_do_not_move(app: FastAPI, peer: str) -> None:
    app.state.tokens.create("phone")
    app.state.connection.tailscale = FakeTailscale()
    seen = []
    for headers in ({}, FORGED):
        client = TestClient(app, client=(peer, 50000), headers={**headers, "Host": NAME})
        app.state.pairing._attempts.seen.clear()
        app.state.pair_requests._requests.clear()
        client.post("/v1/pair/claim", json={"code": "ABCD-EFGH", "device_name": "laptop"})
        assert client.post("/v1/pair/requests", json={"device_name": "laptop"}).status_code == 201
        for _ in range(10):
            client.get("/v1/me", headers={"Authorization": "Bearer wrong"})
        incident = app.state.incidents.tracker.snapshot(datetime.now(UTC))
        seen.append((
            list(app.state.pairing._attempts.seen),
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
