"""What the `muxtower` command asks that pairs, joins, leaves or revokes waits for the owner's confirmation on a device,
once a device was ever paired here (the pairing latch, `auth/latch.py`): any process of the owner's can read the
command's token, an agent's too. Agents need that token for nothing: they read versions over MCP (`versions`) and
fire triggers with their session's own token. Made-up data only."""

import logging
import os
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.auth.latch import LATCH_FILE
from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.cli import pair as cli_pair
from muxtower.cli.client import LocalDaemon
from muxtower.hooks.ports import MCP_TOKEN_ENV
from muxtower.sessions.models import CreateSession
from tests.fakes import FakeTmux
from tests.test_teams import _tool


def _cli(app: FastAPI) -> dict[str, str]:
    return {"Authorization": f"Bearer {app.state.tokens.extra[CLI_TOKEN_NAME]}"}


def _claim(client: TestClient, code: str, name: str) -> Any:
    return client.post("/v1/pair/claim", json={"code": code, "device_name": name})


def _paired(app: FastAPI, client: TestClient, name: str = "phone") -> dict[str, str]:
    """A device paired as the owner pairs one (latched from then on): its header."""
    code = app.state.pairing.create_code("test")
    claimed = _claim(client, code.code, name)
    assert claimed.status_code == 200, claimed.text
    return {"Authorization": f"Bearer {claimed.json()['token']}"}


def _inbox(app: FastAPI) -> list[str]:
    return [item.text for item in app.state.inbox.inbox().items]


def test_a_fresh_install_pairs_at_once_and_tells_its_first_device_once(
    make_app: Callable[..., FastAPI], tmp_path: Path
) -> None:
    app = make_app()
    client = TestClient(app)
    latch = tmp_path / "state" / LATCH_FILE
    assert not latch.exists()
    made = client.post("/v1/pair/codes", headers=_cli(app))
    assert made.status_code == 200, made.text  # no device yet: nothing could confirm
    assert _claim(client, made.json()["code"], "phone").status_code == 200
    assert latch.exists() and latch.stat().st_mode & 0o777 == 0o600
    [told] = [t for t in _inbox(app) if "without a confirmation" in t]
    assert told.startswith("phone was paired at ") and "no device was paired here yet" in told
    audit = app.state.audit
    with audit.db.connect() as conn:
        rows = conn.execute("SELECT actor, detail FROM audit_log WHERE action = 'paired'").fetchall()
    assert [tuple(r) for r in rows] == [("phone", "via CLI")]
    _paired(app, client, "tablet")  # a device's own code, the next one: not told again, not "via CLI"
    assert len([t for t in _inbox(app) if "without a confirmation" in t]) == 1


def test_once_latched_a_pairing_code_waits_for_a_device_and_works_once_allowed(
    make_app: Callable[..., FastAPI],
) -> None:
    app = make_app()
    client = TestClient(app)
    phone = _paired(app, client)
    confirmations = app.state.cli_confirmations
    pushed: list[str] = []
    tell = confirmations.tell
    confirmations.tell = lambda title, text: (pushed.append(f"{title} {text}"), tell(title, text))[1]
    asked = client.post("/v1/pair/codes", headers=_cli(app))
    assert asked.status_code == 202, asked.text
    waiting = asked.json()
    assert waiting["state"] == "pending" and waiting["action"] == "pair_code" and waiting["code"]
    assert _claim(client, waiting["code"], "laptop").status_code == 401  # not until allowed
    [told] = [t for t in _inbox(app) if "asks to" in t]
    assert "only if you are at this machine's terminal now" in told
    assert "Allow or deny it in Todo." in told and told in pushed[0]
    # The code is in the 202 to the command that asked, and on a device's read: never anywhere the command's token
    # (an agent can read it) reads after, nor in Todo or a push, so none can claim it once the owner allows it.
    code = waiting["code"]
    for path in ("/v1/confirmations", f"/v1/confirmations/{waiting['id']}", "/v1/inbox"):
        read = client.get(path, headers=_cli(app))
        assert read.status_code == 200 and code not in read.text, (path, read.text)
    assert code not in str(app.state.inbox.inbox().model_dump()) and pushed and code not in pushed[0]
    listed = client.get("/v1/confirmations", headers=phone).json()
    assert [(c["id"], c["code"]) for c in listed] == [(waiting["id"], code)]
    assert client.get(f"/v1/confirmations/{waiting['id']}", headers=phone).json()["code"] == code
    # The command cannot allow what it asked.
    assert client.post(f"/v1/confirmations/{waiting['id']}/allow", headers=_cli(app)).status_code == 409
    allowed = client.post(f"/v1/confirmations/{waiting['id']}/allow", headers=phone)
    assert allowed.status_code == 200 and allowed.json()["state"] == "allowed", allowed.text
    assert client.get(f"/v1/confirmations/{waiting['id']}", headers=_cli(app)).json()["state"] == "allowed"
    assert _claim(client, waiting["code"], "laptop").status_code == 200
    assert not [t for t in _inbox(app) if "asks to" in t]  # its Todo item is done
    assert client.post(f"/v1/confirmations/{waiting['id']}/deny", headers=phone).status_code == 409


def test_denied_or_unanswered_nothing_is_done(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    client = TestClient(app)
    phone = _paired(app, client)
    denied = client.post("/v1/pair/codes", headers=_cli(app)).json()
    assert client.post(f"/v1/confirmations/{denied['id']}/deny", headers=phone).json()["state"] == "denied"
    assert _claim(client, denied["code"], "laptop").status_code == 401
    late = client.post("/v1/pair/codes", headers=_cli(app)).json()
    confirmations = app.state.cli_confirmations
    now = confirmations.clock()
    confirmations.clock = lambda: now + timedelta(minutes=6)
    assert client.get(f"/v1/confirmations/{late['id']}", headers=_cli(app)).json()["state"] == "expired"
    assert client.post(f"/v1/confirmations/{late['id']}/allow", headers=phone).status_code == 409
    assert client.get("/v1/confirmations", headers=phone).json() == []


def test_one_unanswered_leaves_no_allow_behind(make_app: Callable[..., FastAPI]) -> None:
    """At its time it expires on its own (`sweep`, run by a timer): its Todo item is done, though nobody reads it."""
    app = make_app()
    client = TestClient(app)
    _paired(app, client)
    client.post("/v1/pair/codes", headers=_cli(app))
    assert [t for t in _inbox(app) if "asks to" in t]
    confirmations = app.state.cli_confirmations
    now = confirmations.clock()
    confirmations.clock = lambda: now + timedelta(minutes=6)
    confirmations.sweep()
    assert not [t for t in _inbox(app) if "asks to" in t]


def test_revoking_joining_and_leaving_wait_too_and_a_devices_own_never_does(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    client = TestClient(app)
    phone = _paired(app, client)
    tablet = _paired(app, client, "tablet")
    revoke = client.delete("/v1/devices/tablet", headers=_cli(app))
    assert revoke.status_code == 202 and revoke.json()["action"] == "revoke_device", revoke.text
    assert client.get("/v1/devices", headers=tablet).status_code == 200  # not yet
    client.post(f"/v1/confirmations/{revoke.json()['id']}/allow", headers=phone)
    assert client.get("/v1/devices", headers=tablet).status_code == 401
    leave = client.delete("/v1/hub", headers=_cli(app))
    assert leave.status_code == 202 and leave.json()["action"] == "leave_hub"
    join = client.post("/v1/hub", headers=_cli(app), json={"url": "https://hub.example", "code": "ABCD-EFGH"})
    assert join.status_code == 202 and join.json()["what"] == "join the hub at https://hub.example"
    assert client.post("/v1/pair/codes", headers=phone).status_code == 200  # the owner's own device: at once
    assert client.delete("/v1/hub", headers=phone).status_code != 202  # joined to none: its own answer


def test_with_every_device_gone_the_latch_holds_and_says_how_to_recover(
    make_app: Callable[..., FastAPI], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = make_app()
    client = TestClient(app)
    phone = _paired(app, client)
    assert client.delete("/v1/devices/phone", headers=phone).status_code == 204  # the last one, by itself
    latch = tmp_path / "state" / LATCH_FILE
    locked = client.post("/v1/pair/codes", headers=_cli(app))
    assert locked.status_code == 409 and str(latch) in locked.json()["detail"], locked.text
    again = make_app()  # restarted: the file still says a device was paired
    assert TestClient(again).post("/v1/pair/codes", headers=_cli(again)).status_code == 409
    latch.unlink()  # the owner's recovery: stop the daemon, delete the file, start it
    caplog.set_level(logging.WARNING, logger="muxtower")
    recovered = make_app()
    assert "the pairing latch" in caplog.text and "is gone though a device was paired here before" in caplog.text
    client = TestClient(recovered)
    made = client.post("/v1/pair/codes", headers=_cli(recovered))
    assert made.status_code == 200
    assert _claim(client, made.json()["code"], "new-phone").status_code == 200
    [told] = [t for t in _inbox(recovered) if t.startswith("new-phone was paired")]
    assert "without a confirmation" in told and "was gone, though devices had been paired here before" in told


def test_an_install_from_before_the_latch_is_latched_for_its_devices(
    make_app: Callable[..., FastAPI], tmp_path: Path
) -> None:
    app = make_app()
    app.state.tokens.create("phone")  # paired before the latch existed
    again = make_app()
    assert (tmp_path / "state" / LATCH_FILE).exists()
    assert TestClient(again).post("/v1/pair/codes", headers=_cli(again)).status_code == 202


class _Waiting:
    def __init__(self, states: list[str]) -> None:
        self.states = states
        self.asked: list[str] = []

    def request(self, method: str, path: str, body: Any = None) -> Any:
        self.asked.append(f"{method} {path}")
        return {"id": "c1", "state": self.states.pop(0), "error": None}


@pytest.mark.parametrize(("states", "done"), [(["pending", "allowed"], True), (["denied"], False)])
def test_the_command_waits_for_the_answer(states: list[str], done: bool, capsys: pytest.CaptureFixture[str]) -> None:
    daemon: Any = _Waiting(states)
    pending = {"id": "c1", "action": "pair_code", "state": "pending", "code": "ABCD-EFGH",
               "expires_at": "2026-01-01T10:05:00+00:00"}  # fmt: skip
    assert cli_pair.confirmed(daemon, pending, sleep=lambda _s: None) is done
    assert daemon.asked == ["GET /v1/confirmations/c1"] * len(daemon.asked) and daemon.asked
    said = capsys.readouterr().err
    assert "ABCD-EFGH" in said and ("denied on a device" in said) is not done
    assert cli_pair.confirmed(daemon, {"code": "X", "expires_at": "now"}) is True  # no 202: nothing to wait for


def test_an_agent_reads_versions_with_its_own_token(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path
) -> None:
    from muxtower import __version__

    app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="pm"))
    [pane] = tmux.panes.values()
    token = str(pane.env[MCP_TOKEN_ENV])
    app.state.nodes.claim("build-box")
    said = _tool(client, token, "versions")
    assert f"(the hub, this machine): {__version__}" in said and "build-box: unknown (offline)" in said, said


def test_an_agents_script_fires_a_trigger_with_its_sessions_own_token(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="watcher"))
    [pane] = tmux.panes.values()
    token = str(pane.env[MCP_TOKEN_ENV])
    watcher = next(iter(app.state.directory.list()))
    action = {"kind": "deliver", "to": watcher.id}  # to the session itself: it may fire it (`may_fire`)
    made = client.post("/v1/triggers", headers=auth, json={"name": "nightly", "action": action})
    assert made.status_code == 201, made.text
    fired = client.post("/v1/triggers/fire-by-name", headers={"Authorization": f"Bearer {token}"},
                        json={"name": "nightly"})  # fmt: skip
    assert fired.status_code == 200, fired.text
    with app.state.audit.db.connect() as conn:
        actor = conn.execute("SELECT actor FROM audit_log WHERE action = 'trigger_fire'").fetchone()[0]
    assert actor.startswith("session ")
    wrong = client.post("/v1/triggers/fire-by-name", headers={"Authorization": "Bearer session.x.y"},
                        json={"name": "nightly"})  # fmt: skip
    assert wrong.status_code == 401
    # The command sends it: the session's own token when it runs in one, the CLI's otherwise.
    sent: list[str] = []

    class Answer:
        def __enter__(self) -> "Answer":
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def read(self) -> bytes:
            return b"{}"

    def urlopen(req: Any, timeout: float) -> Answer:
        sent.append(req.headers["Authorization"])
        return Answer()

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    daemon = LocalDaemon(app.state.settings)
    monkeypatch.setitem(os.environ, MCP_TOKEN_ENV, token)
    daemon.request("POST", "/v1/triggers/fire-by-name", {"name": "nightly"}, as_session=True)
    daemon.request("GET", "/v1/triggers")
    monkeypatch.delitem(os.environ, MCP_TOKEN_ENV)
    daemon.request("POST", "/v1/triggers/fire-by-name", {"name": "nightly"}, as_session=True)
    cli = f"Bearer {app.state.tokens.extra[CLI_TOKEN_NAME]}"
    assert sent == [f"Bearer {token}", cli, cli]


def test_a_session_fires_only_its_projects_triggers_or_its_own(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    make = app.state.sessions.create
    mine = make(CreateSession(runtime="claude", cwd=str(tmp_path), name="watcher"))
    theirs = make(CreateSession(runtime="claude", cwd=str(tmp_path), name="elsewhere"))
    panes = {p.info.session_name: p for p in tmux.panes.values()}
    token = str(panes[mine.tmux_session].env[MCP_TOKEN_ENV])
    other = str(panes[theirs.tmux_session].env[MCP_TOKEN_ENV])
    assert not _tool(client, token, "set_project", project="acme/web").startswith("ERROR")
    assert not _tool(client, other, "set_project", project="acme/shop").startswith("ERROR")
    for name, to in (("web-nightly", "lead@acme/web"), ("shop-nightly", theirs.id), ("loose", "nobody@")):
        made = client.post("/v1/triggers", headers=auth, json={"name": name, "action": {"kind": "deliver", "to": to}})
        assert made.status_code == 201, made.text

    def fire(name: str, bearer: str = f"Bearer {token}") -> Any:
        return client.post("/v1/triggers/fire-by-name", headers={"Authorization": bearer}, json={"name": name})

    assert fire("web-nightly").status_code == 200  # its project's
    refused = fire("shop-nightly")
    assert refused.status_code == 409 and "not a trigger of your project" in refused.text, refused.text
    assert fire("loose").status_code == 409
    assert not _tool(client, token, "create_trigger", name="my-feed", instruction="Read it.").startswith("ERROR")
    assert fire("my-feed").status_code == 200  # its own (dropped until the owner approves it)
    assert fire("web-nightly", f"Basic {token}").status_code == 401  # a bearer only, as for a device
    assert client.post("/v1/triggers/fire-by-name", headers=_cli(app), json={"name": "shop-nightly"}).status_code == 200
