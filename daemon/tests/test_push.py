from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.notify.ports import SendResult, StoredSubscription
from muxtower.notify.webpush_sender import subject
from tests import screens
from tests.fakes import FakeTmux


class FakeSender:
    public_key = "pk"

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.gone: set[str] = set()

    def send(self, sub: StoredSubscription, payload: str) -> SendResult:
        if sub.endpoint in self.gone:
            return "gone"
        self.sent.append((sub.endpoint, payload))
        return "sent"


SUB = {"endpoint": "https://push.example/a", "keys": {"p256dh": "k", "auth": "a"}, "client_ref": "daemon-1"}


def test_push_on_attention_respects_filters(app: FastAPI, client: TestClient, auth: dict[str, str],
                                            tmux: FakeTmux) -> None:  # fmt: skip
    sender = FakeSender()
    app.state.push.sender = sender
    assert client.post("/v1/push/subscriptions", json=SUB, headers=auth).status_code == 200
    only_plans = {**SUB, "endpoint": "https://push.example/b", "states": ["plan_review"]}
    client.post("/v1/push/subscriptions", json=only_plans, headers=auth)

    tmux.add_pane("default", "work", "claude").screen = screens.QUESTION
    result = app.state.monitor.tick()
    assert app.state.push.notify(result.attention[0]) == 1
    endpoint, payload = sender.sent[0]
    assert endpoint == "https://push.example/a" and '"client_ref":"daemon-1"' in payload


def test_gone_subscription_is_removed(app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux) -> None:
    sender = FakeSender()
    sender.gone.add(SUB["endpoint"])  # type: ignore[arg-type]
    app.state.push.sender = sender
    client.post("/v1/push/subscriptions", json=SUB, headers=auth)
    tmux.add_pane("default", "work", "claude").screen = screens.QUESTION
    app.state.push.notify(app.state.monitor.tick().attention[0])
    assert app.state.push.repo.list() == []


def test_finished_turns_notify_subscriptions_that_want_them(app: FastAPI, client: TestClient, auth: dict[str, str],
                                                           tmux: FakeTmux) -> None:  # fmt: skip
    sender = FakeSender()
    app.state.push.sender = sender
    client.post("/v1/push/subscriptions", json=SUB, headers=auth)
    quiet = {**SUB, "endpoint": "https://push.example/quiet", "done": False}
    assert client.post("/v1/push/subscriptions", json=quiet, headers=auth).json()["done"] is False

    tmux.add_pane("default", "work", "claude").screen = screens.IDLE
    app.state.monitor.tick()
    (session,) = app.state.directory.list()
    assert app.state.push.notify_done(session.id) == 1
    endpoint, payload = sender.sent[0]
    assert endpoint == SUB["endpoint"] and '"kind":"done"' in payload and '"title":"work"' in payload


def test_finished_push_notifies_even_while_watching_without_immediate_clear(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    sender = FakeSender()
    app.state.push.sender = sender
    client.post("/v1/push/subscriptions", json=SUB, headers=auth)
    tmux.add_pane("default", "work", "claude").screen = screens.IDLE
    tmux.add_pane("default", "codex-work", "codex").screen = screens.IDLE
    app.state.monitor.tick()
    sessions = {s.name: s for s in app.state.directory.list()}

    for name in ("work", "codex-work"):
        sid = sessions[name].id
        # Simulate an older notification still tracked, then mark read (watching) before the next turn finishes.
        app.state.push._shown[app.state.push.repo.list()[0].id] = {sid: 1.0}
        client.post(f"/v1/sessions/{sid}/read", json={}, headers=auth)
        assert app.state.push.notify_done(sid) == 1
        assert '"kind":"done"' in sender.sent[-1][1]
        # Must not immediately send a clearing push that replaces the fresh completion banner.
        assert app.state.push.clear_settled() == 0


def test_a_revoked_device_gets_no_more_pushes(app: FastAPI, client: TestClient, auth: dict[str, str],
                                              tmux: FakeTmux) -> None:  # fmt: skip
    sender = FakeSender()
    app.state.push.sender = sender
    _, other = app.state.tokens.create("old browser")
    client.post("/v1/push/subscriptions", json=SUB, headers=auth)
    old = {**SUB, "endpoint": "https://push.example/old"}
    client.post("/v1/push/subscriptions", json=old, headers={"Authorization": f"Bearer {other}"})
    assert client.delete("/v1/devices/old browser", headers=auth).status_code == 204

    tmux.add_pane("default", "work", "claude").screen = screens.QUESTION
    assert app.state.push.notify(app.state.monitor.tick().attention[0]) == 1
    assert [endpoint for endpoint, _ in sender.sent] == ["https://push.example/a"]
    assert [s.device for s in app.state.push.repo.list()] == ["phone"]


def test_pushes_are_signed_with_a_contact_apple_accepts() -> None:
    assert subject("mailto:me@example.com", "https://hub.example") == "mailto:me@example.com"
    assert subject(None, "https://hub.example/") == "https://hub.example"  # this daemon's own address
    assert subject(None, "http://192.168.1.5:8731") == subject(None, None) == "mailto:muxtower@localhost"


def test_team_trust_does_not_send_informational_push(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    sender = FakeSender()
    app.state.push.sender = sender
    client.post("/v1/push/subscriptions", json=SUB, headers=auth)
    tmux.add_pane("default", "work", "claude").screen = screens.IDLE
    app.state.monitor.tick()
    (session,) = app.state.directory.list()
    assert app.state.push.notify_team_trusted(session.id, "/repo", "team-a") == 0
    assert sender.sent == []
