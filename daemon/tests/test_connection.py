"""GET /v1/connection and turning Funnel off. A made-up tailnet; no real `tailscale` runs."""

import logging
import os
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.app import create_app
from muxtower.auth.deps import CLI_WRITES
from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.config import load_settings
from muxtower.connection import tailscale as adapter
from muxtower.connection.models import TurnOffError
from muxtower.connection.ports import TailscaleUnread
from muxtower.connection.serve_config import TailnetState
from muxtower.connection.tailscale import TailscaleCli
from tests.connection_fakes import NAME, PORT, TARGET, FakeTailscale, NoTailscale, serving, status
from tests.fakes import FakeTmux

URL = f"https://{NAME}"
OFF = "/v1/connection/funnel/off"


@pytest.fixture
def fake(app: FastAPI) -> FakeTailscale:
    fake = FakeTailscale()
    app.state.connection.tailscale = fake
    app.state.connection.wait = 0
    return fake


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app, client=("127.0.0.1", 50000))


def cli_auth(app: FastAPI) -> dict[str, str]:
    _, token = app.state.tokens.create("spare")
    app.state.tokens.repo.remove("spare")
    app.state.tokens.extra[CLI_TOKEN_NAME] = token
    return {"Authorization": f"Bearer {token}"}


def get(client: TestClient, auth: dict[str, str], **headers: str) -> dict[str, Any]:
    answer = client.get("/v1/connection", headers={**auth, **headers})
    assert answer.status_code == 200, answer.text
    found: dict[str, Any] = answer.json()
    return found


def finish(app: FastAPI) -> None:
    app.state.connection.running.join(10)
    assert not app.state.connection.running.is_alive()


def audited(app: FastAPI) -> list[tuple[str, str, str]]:
    with app.state.audit.db.connect() as conn:
        rows: list[sqlite3.Row] = conn.execute(
            "SELECT actor, action, detail FROM audit_log WHERE action LIKE 'funnel-off%' ORDER BY id"
        ).fetchall()
    return [(r["actor"], r["action"], r["detail"]) for r in rows]


def test_a_path_and_the_tailnet_are_said_apart(client: TestClient, auth: dict[str, str], fake: FakeTailscale) -> None:
    fake.config = serving(funnel=False)
    path = get(client, auth)
    assert (path["kind"], path["reach"], path["listener"], path["client"]) == (
        "loopback", "local", "primary", "127.0.0.1",
    )  # fmt: skip
    assert path["tailnet"] == {
        "name": NAME, "addresses": ["100.64.0.10", "fd7a:115c:a1e0::10"], "ports": [{"port": 443, "funnel": False}],
    }  # fmt: skip
    assert path["funnel_url"] is None and path["steps"] == [] and path["funnel_steps"] == []
    assert client.get("/v1/connection").status_code == 401


@pytest.mark.parametrize(
    ("config", "mode", "limited"),
    [
        ("", None, True),
        ('lan = "approved"\n', "approved", True),
        ('lan = "approved"\nlan_networks = ["192.168.77.0/24 via 192.168.77.1"]\n', "approved", True),
        ('lan = "approved"\nlan_networks = ["192.168.77.0/24 via any"]\n', "ranges", False),
        ('lan = "private"\nlan_networks = ["192.168.77.0/24 via any"]\n', "every", False),
    ],
)
def test_lan_mode_is_said_whichever_way_a_device_came(
    app: FastAPI, client: TestClient, auth: dict[str, str], fake: FakeTailscale, tmp_path: Path,
    config: str, mode: str | None, limited: bool,
) -> None:  # fmt: skip
    app.state.lan.config_file = tmp_path / "lan.toml"
    app.state.lan.config_file.write_text(config)
    app.state.lan._read_config()
    found = get(client, auth)
    assert found["kind"] == "loopback"
    if mode is None:
        assert found["lan"] is None
        return
    assert found["lan"]["mode"] == mode and "192.168" not in str(found["lan"])
    command = "muxtower expose lan --this-network"
    assert [step["command"] for step in found["lan"]["steps"]] == ([] if limited else [command])


def test_a_proxys_client_is_shown_as_an_ip_and_no_header_value_is(
    client: TestClient, auth: dict[str, str], fake: FakeTailscale
) -> None:
    sent = {"CF-Connecting-IP": "marker-one", "CF-Ray": "marker-two", "X-Forwarded-For": "203.0.113.7",
            "Tailscale-User-Login": "marker-three"}  # fmt: skip
    answer = client.get("/v1/connection", headers={**auth, **sent})
    assert answer.json()["kind"] == "cloudflare" and answer.json()["reported"] is True
    assert answer.json()["client"] == "203.0.113.7" and "marker" not in answer.text


def test_funnel_on_makes_a_tailscale_path_public(client: TestClient, auth: dict[str, str], fake: FakeTailscale) -> None:
    for header in ("Tailscale-User-Login", "Tailscale-Funnel-Request"):
        path = get(client, auth, **{header: "?1"})
        assert (path["reach"], path["reported"]) == ("public", False)
    fake.unread = "Tailscale is not running"
    app_state = client.app.state.connection  # type: ignore[attr-defined]
    app_state._read_at = None
    path = get(client, auth, **{"Tailscale-Funnel-Request": "?1"})
    assert (path["reach"], path["reported"], path["tailnet"]) == ("public", True, None)
    assert path["steps"]


def test_the_public_address_is_for_a_device_only(
    app: FastAPI, client: TestClient, auth: dict[str, str], fake: FakeTailscale
) -> None:
    assert get(client, auth)["funnel_url"] == URL
    assert get(client, cli_auth(app))["funnel_url"] is None
    assert ("POST", OFF) not in CLI_WRITES
    refused = client.post(OFF, json={"url": URL}, headers=cli_auth(app))
    assert refused.status_code == 409 and fake.served == []
    assert client.post(OFF, json={"url": URL}).status_code == 401
    assert not [name for name in app.state.mcp.tools if "funnel" in name or "connection" in name]


@pytest.mark.parametrize("why", ["Tailscale is not installed", "Tailscale did not answer in time"])
def test_an_unread_tailscale_is_no_error_kept_and_said_once(
    app: FastAPI, client: TestClient, auth: dict[str, str], fake: FakeTailscale, why: str,
    caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    now = [0.0]
    app.state.connection.clock = lambda: now[0]
    fake.unread = why
    with caplog.at_level(logging.INFO, "muxtower.connection"):
        for now[0] in (0.0, 30.0, 59.0):
            assert get(client, auth)["tailnet"] is None
        assert fake.reads == 1  # a failure is kept as long as an answer
        now[0] = 61.0
        get(client, auth)
    assert fake.reads == 2 and [r.getMessage() for r in caplog.records] == [f"connection paths: {why}"]


def test_funnel_off(
    app: FastAPI, client: TestClient, auth: dict[str, str], fake: FakeTailscale, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        answer = client.post(OFF, json={"url": URL}, headers=auth)
        assert answer.status_code == 202, answer.text
        finish(app)
    assert fake.served == [(443, TARGET)]
    path = get(client, auth)
    assert path["tailnet"]["ports"] == [{"port": 443, "funnel": False}]  # its tailnet address stays
    assert path["funnel_url"] is None and path["turn_off"] == {"state": "idle", "error": None, "message": None}
    assert audited(app) == [("phone", "funnel-off asked", "port 443"), ("phone", "funnel-off done", "port 443")]
    assert "tail0000" not in caplog.text


@pytest.mark.parametrize(
    ("says", "works", "after", "error"),
    [
        (TurnOffError.NEEDS_OPERATOR, False, None, "needs_operator"),
        (TurnOffError.TIMED_OUT, False, None, "timed_out"),
        (None, False, None, "still_on"),  # it said it did: only the read after counts
        (TurnOffError.TIMED_OUT, True, None, None),
        (None, True, "Tailscale is not running", "unconfirmed"),
    ],
)
def test_only_the_read_after_says_off(
    app: FastAPI, client: TestClient, auth: dict[str, str], fake: FakeTailscale,
    says: TurnOffError | None, works: bool, after: str | None, error: str | None,
) -> None:  # fmt: skip
    fake.says, fake.works, fake.after = says, works, after
    assert client.post(OFF, json={"url": URL}, headers=auth).status_code == 202
    finish(app)
    said = get(client, auth)["turn_off"]
    assert said["error"] == error and said["state"] == ("failed" if error else "idle")
    assert (said["message"] is None) == (error is None)
    assert audited(app)[-1][1:] == (
        ("funnel-off failed", f"port 443: {error}") if error else ("funnel-off done", "port 443")
    )


def refused(app: FastAPI, client: TestClient, auth: dict[str, str], fake: FakeTailscale, url: str = URL) -> None:
    app.state.connection._read_at = None
    assert client.post(OFF, json={"url": url}, headers=auth).status_code == 409
    assert fake.served == [] and audited(app) == []


def test_refused_where_it_would_touch_something_else(
    app: FastAPI, client: TestClient, auth: dict[str, str], fake: FakeTailscale
) -> None:
    refused(app, client, auth, fake, url=f"{URL}:8443")
    fake.config = serving(Services={"svc:web": {"TCP": {"443": {"HTTPS": True}}}})
    refused(app, client, auth, fake)
    path = get(client, auth)
    assert path["funnel_url"] is None and path["funnel_steps"][2]["command"] == "tailscale funnel --https=443 off"
    fake.config = serving(funnel=False)
    refused(app, client, auth, fake)
    fake.unread = "Tailscale is not running"
    refused(app, client, auth, fake)


@pytest.mark.parametrize(
    ("proxy", "cli", "daemon", "can"),
    [
        (TARGET, (1, 52, 0), "1.52.0", True),
        (TARGET, (1, 106, 0), "1.50.1", False),  # the command is new enough, tailscaled is not
        (TARGET, (1, 50, 1), "1.106.0", False),
        (TARGET, None, "1.106.0", False),
        (TARGET, (1, 106, 0), "devel", False),
        (f"http://localhost:{PORT}", (1, 106, 0), "1.66.0", False),
        (f"http://localhost:{PORT}", (1, 70, 0), "1.70.0", True),
        (f"http://[::1]:{PORT}", (1, 100, 0), "1.106.0", False),
        (f"http://[::1]:{PORT}", (1, 106, 0), "1.106.0", True),
    ],
)
def test_the_older_of_the_command_and_tailscaled_counts(
    app: FastAPI, client: TestClient, auth: dict[str, str], fake: FakeTailscale,
    proxy: str, cli: tuple[int, int, int] | None, daemon: str, can: bool,
) -> None:  # fmt: skip
    fake.config, fake.cli, fake.version = serving(proxy=proxy), cli, daemon
    assert get(client, auth)["funnel_url"] == (URL if can else None)
    if can:
        assert client.post(OFF, json={"url": URL}, headers=auth).status_code == 202
        finish(app)
        assert fake.served == [(443, proxy)]
    else:
        refused(app, client, auth, fake)


def test_one_run_at_a_time(app: FastAPI, client: TestClient, auth: dict[str, str], fake: FakeTailscale) -> None:
    go, serve = threading.Event(), fake.serve

    def slow(https: int, proxy: str) -> TurnOffError | None:
        assert go.wait(10)
        return serve(https, proxy)

    fake.serve = slow  # type: ignore[method-assign]
    assert client.post(OFF, json={"url": URL}, headers=auth).status_code == 202
    assert get(client, auth)["turn_off"]["state"] == "running"
    assert client.post(OFF, json={"url": URL}, headers=auth).status_code == 409
    go.set()
    finish(app)
    assert fake.served == [(443, TARGET)] and get(client, auth)["turn_off"]["state"] == "idle"


def test_a_turn_off_that_breaks_names_nothing_and_is_audited(
    app: FastAPI, client: TestClient, auth: dict[str, str], fake: FakeTailscale, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(https: int, proxy: str) -> TurnOffError | None:
        raise RuntimeError(f"cannot serve {NAME}")

    fake.serve = broken  # type: ignore[method-assign]
    with caplog.at_level(logging.DEBUG):
        assert client.post(OFF, json={"url": URL}, headers=auth).status_code == 202
        finish(app)
    said = [r for r in caplog.records if r.name == "muxtower.connection"]
    assert [r.getMessage() for r in said] == ["turning Funnel off stopped: RuntimeError"]
    assert said[0].exc_info is None and "tail0000" not in caplog.text
    assert audited(app)[-1] == ("phone", "funnel-off failed", "port 443: unconfirmed")
    assert get(client, auth)["turn_off"]["error"] == "unconfirmed"


def test_an_audit_that_fails_still_ends_the_run(
    app: FastAPI, client: TestClient, auth: dict[str, str], fake: FakeTailscale
) -> None:
    service = app.state.connection
    assert client.post(OFF, json={"url": URL}, headers=auth).status_code == 202
    finish(app)

    def broken(*_: object) -> None:
        raise sqlite3.OperationalError("disk full")

    service.record = broken
    service._run.acquire()
    service._close(443, TARGET, "phone")
    assert get(client, auth)["turn_off"]["state"] == "idle"


def test_a_run_stopped_by_more_than_an_error_is_released(
    app: FastAPI, client: TestClient, auth: dict[str, str], fake: FakeTailscale
) -> None:
    def stopped(https: int, proxy: str) -> TurnOffError | None:
        raise SystemExit

    fake.serve = stopped  # type: ignore[method-assign]
    service = app.state.connection
    service._run.acquire()
    with pytest.raises(SystemExit):
        service._close(443, TARGET, "phone")
    assert not service._run.locked()
    turn_off = get(client, auth)["turn_off"]
    assert (turn_off["state"], turn_off["error"]) == ("failed", "unconfirmed")


def test_a_slow_read_holds_no_other_request(app: FastAPI, fake: FakeTailscale) -> None:
    service, now = app.state.connection, [0.0]
    service.clock = lambda: now[0]
    read, reading, go = fake.state, threading.Event(), threading.Event()

    def slow(port: int) -> TailnetState:
        reading.set()
        assert go.wait(10)
        return read(port)

    fake.state = slow  # type: ignore[method-assign]
    for known in (False, True):  # nothing read yet: not known; later: the last answer, though it is old
        first = threading.Thread(target=service._tailnet)
        first.start()
        assert reading.wait(10)
        state, _ = service._tailnet()  # on this thread: it would hang here if it waited
        assert (state is not None) is known
        go.set()
        first.join(10)
        assert service._tailnet()[0] is not None
        reading.clear()
        go.clear()
        now[0] += 61
    assert fake.reads == 2


def test_no_app_a_test_builds_has_the_real_command(
    make_app: Callable[..., FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    called = tmp_path / "called"
    trap = tmp_path / "bin" / "tailscale"
    trap.parent.mkdir()
    trap.write_text(f'#!/bin/sh\necho "$@" >> "{called}"\n')
    trap.chmod(0o755)
    monkeypatch.setenv("PATH", str(trap.parent), prepend=os.pathsep)
    settings = load_settings(
        config_file=tmp_path / "none.toml",
        env={},
        overrides={"state_dir": tmp_path / "s", "config_dir": tmp_path / "c"},
    )
    for app in (make_app(), create_app(settings, tmux=FakeTmux(), run_loops=False)):
        assert isinstance(app.state.connection.tailscale, NoTailscale)
        _, token = app.state.tokens.create("phone")
        path = get(TestClient(app), {"Authorization": f"Bearer {token}"})
        assert path["tailnet"] is None and path["funnel_url"] is None
    with pytest.raises(TailscaleUnread, match="not installed"):
        TailscaleCli().state(PORT)
    assert not called.exists()


# --- the command itself, a script in its place ---------------------------------------------------------------

SCRIPT = """#!/bin/sh
echo "$@" >> "{dir}/calls"
case "$1 $2" in
  "status --json") cat "{dir}/status" ;;
  "serve status") cat "{dir}/serve" ;;
  "version ") echo "1.98.1"; echo "  commit 0000" ;;
  "serve --bg") echo "secret words: {name}" >&2; {serve} ;;
esac
"""


@pytest.fixture
def script(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], Path]:
    def write(serve: str = "exit 0") -> Path:
        file = tmp_path / "tailscale"
        file.write_text(SCRIPT.format(dir=tmp_path, name=NAME, serve=serve))
        file.chmod(0o755)
        monkeypatch.setattr(adapter, "find_tailscale", lambda: str(file))
        return tmp_path

    return write


def test_the_command_is_read(script: Callable[[str], Path]) -> None:
    import json

    folder = script("exit 0")
    (folder / "status").write_text(json.dumps(status()))
    (folder / "serve").write_text(json.dumps(serving()))
    cli = TailscaleCli()
    assert [(p.port, p.funnel) for p in cli.state(PORT).ports] == [(443, True)] and cli.cli_version() == (1, 98, 1)
    assert cli.serve(443, TARGET) is None
    assert (folder / "calls").read_text().splitlines()[-1] == f"serve --bg --https=443 {TARGET}"
    (folder / "serve").write_text("null")
    assert cli.state(PORT).ports == ()
    for bad in ("[1]", "not json"):
        (folder / "serve").write_text(bad)
        with pytest.raises(TailscaleUnread, match="a form muxtower does not know"):
            cli.state(PORT)
    (folder / "status").write_text('{"BackendState": "Stopped"}')
    with pytest.raises(TailscaleUnread, match="not running"):
        cli.state(PORT)


@pytest.mark.parametrize(
    ("serve", "why"),
    [
        ("echo 'Access denied: serve config denied' >&2; exit 1", TurnOffError.NEEDS_OPERATOR),
        ("echo 'failed to connect to local tailscaled' >&2; exit 1", TurnOffError.NOT_RUNNING),
        ("exit 3", TurnOffError.STILL_ON),
        ("exec sleep 30", TurnOffError.TIMED_OUT),
    ],
)
def test_a_failure_becomes_fixed_words(
    script: Callable[[str], Path], monkeypatch: pytest.MonkeyPatch, serve: str, why: TurnOffError
) -> None:
    script(serve)
    monkeypatch.setattr(adapter, "SERVE_SECONDS", 1.0)
    assert TailscaleCli().serve(443, TARGET) is why


def test_no_command_is_not_known(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adapter, "find_tailscale", lambda: None)
    with pytest.raises(TailscaleUnread, match="not installed"):
        TailscaleCli().state(PORT)
    assert TailscaleCli().cli_version() is None and TailscaleCli().serve(443, TARGET) is TurnOffError.NOT_RUNNING
