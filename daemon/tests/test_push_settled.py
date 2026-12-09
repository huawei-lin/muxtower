"""A push also says which earlier notifications can go: the sessions seen or answered since."""

import json

from muxtower.notify.models import Subscribe
from muxtower.notify.service import PushService
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import PendingAction, Session
from tests.test_notify_text import session
from tests.test_push import SUB, FakeSender
from tests.test_push_levels import Subscriptions


class Directory:
    marks = None

    def __init__(self, *sessions: Session) -> None:
        self.now = {s.id: s for s in sessions}

    def find(self, session_id: str) -> Session | None:
        return self.now.get(session_id)


def asking(sid: str) -> Session:
    pending = PendingAction(state=AgentState.NEEDS_PERMISSION, tool_name="Bash")
    return session(id=sid, state=AgentState.NEEDS_PERMISSION, needs_attention=True, pending=pending)


def test_the_next_push_names_the_sessions_seen_or_answered_since() -> None:
    sender = FakeSender()
    directory = Directory(asking("a"), session(id="b", unread=True), asking("c"))
    service = PushService(Subscriptions(Subscribe(**SUB)), sender, directory, "hub", lambda _: True)  # type: ignore[arg-type]
    assert service.notify("a") == 1 and service.notify_done("b") == 1
    assert json.loads(sender.sent[-1][1])["settled"] == []  # "a" still waits for the owner

    directory.now["a"] = session(id="a")  # answered
    directory.now["b"] = session(id="b", unread=False)  # read
    assert service.notify("c") == 1
    assert sorted(json.loads(sender.sent[-1][1])["settled"]) == ["a", "b"]

    directory.now["c"] = session(id="c")
    directory.now["a"] = asking("a")
    assert service.notify("a") == 1
    assert json.loads(sender.sent[-1][1])["settled"] == ["c", "b"]  # retry "b", and keep the new request for "a"


def test_daemon_news_retries_a_clear_the_phone_may_have_held() -> None:
    sender = FakeSender()
    directory = Directory(asking("a"), session(id="b", unread=True))
    service = PushService(Subscriptions(Subscribe(**SUB)), sender, directory, "hub", lambda _: True)  # type: ignore[arg-type]
    assert service.notify("a") == 1
    assert service.notify_done("b") == 1

    directory.now["b"] = session(id="b")
    # If "a" was dismissed on the phone, its worker will hold "b" to leave a visible notification.
    assert service.clear_settled() == 1
    assert json.loads(sender.sent[-1][1])["settled"] == ["b"]

    assert service.notify_interrupted(1) == 1
    recovery = json.loads(sender.sent[-1][1])
    assert recovery["kind"] == "recovery" and recovery["settled"] == ["b"]
    assert service.notify_login_expired() == 1
    assert json.loads(sender.sent[-1][1])["settled"] == ["b"]


def test_settled_notifications_are_taken_away_also_when_none_would_stay() -> None:
    """The device's worker shows a quiet notice under each tag it clears, and leaves one of those where
    none of its notifications would stay: the daemon need not wait for the next push."""
    sender = FakeSender()
    directory = Directory(asking("a"), session(id="b", unread=True))
    service = PushService(Subscriptions(Subscribe(**SUB)), sender, directory, "hub", lambda _: True)  # type: ignore[arg-type]
    service.notify("a")
    service.notify_done("b")
    assert service.clear_settled() == 0  # nothing settled: no push

    directory.now["b"] = session(id="b", unread=False)  # read on another device
    before = len(sender.sent)
    assert service.clear_settled() == 1
    clear = json.loads(sender.sent[-1][1])
    assert clear["kind"] == "clear" and clear["settled"] == ["b"] and len(sender.sent) == before + 1
    assert service.clear_settled() == 0  # said once

    directory.now["a"] = session(id="a")  # answered: the last one this device shows
    assert service.clear_settled() == 1
    assert json.loads(sender.sent[-1][1])["settled"] == ["a"]
    directory.now.pop("a")  # gone
    assert service.clear_settled() == 0  # said once


def test_a_gone_session_is_settled_and_apple_devices_get_no_clearing_push() -> None:
    sender = FakeSender()
    directory = Directory(asking("a"), asking("b"))
    apple = Subscribe(**{**SUB, "endpoint": "https://web.push.apple.com/abc"})
    service = PushService(Subscriptions(apple), sender, directory, "hub", lambda _: True)  # type: ignore[arg-type]
    service.notify("a")
    service.notify("b")
    directory.now.pop("a")
    assert service.clear_settled() == 0  # iOS: never a push that shows nothing
    assert json.loads(sender.sent[-1][1])["kind"] == "attention"
    assert service.notify_interrupted(1) == 1
    assert json.loads(sender.sent[-1][1])["settled"] == ["a"]


def test_notifications_shown_before_a_restart_are_still_taken_away_after_it(tmp_path, caplog) -> None:  # type: ignore[no-untyped-def]
    """The case seen: six "Done" notifications; three of them read since (a node's session among them),
    the daemon updated (restarted) in between, and none was taken away. Made-up ids, the real shapes."""
    import logging

    from muxtower.infra.db import Database
    from muxtower.notify.repository import SqliteShownStore

    db = Database(tmp_path / "m.db")
    db.migrate()
    node, merged, plain = "laptop~0123abcd4567", "5a6b7c8d9e0f", "aa11bb22cc33"
    unread = ["u1", "u2", "laptop~u3"]
    directory = Directory(*(session(id=sid, unread=True) for sid in [node, merged, plain, *unread]))
    subs = Subscriptions(Subscribe(**SUB))
    sender = FakeSender()
    before = PushService(subs, sender, directory, "hub", lambda _: True, SqliteShownStore(db))  # type: ignore[arg-type]
    for sid in [node, merged, plain, *unread]:
        assert before.notify_done(sid) == 1

    # The daemon restarts; then three are read (on another device, or here).
    after = PushService(subs, sender, directory, "hub", lambda _: True, SqliteShownStore(Database(tmp_path / "m.db")))  # type: ignore[arg-type]
    for sid in (node, merged, plain):
        directory.now[sid] = session(id=sid, unread=False)
    caplog.set_level(logging.INFO, "muxtower.push")
    assert after.clear_settled() == 1
    clear = json.loads(sender.sent[-1][1])
    assert clear["kind"] == "clear" and sorted(clear["settled"]) == sorted([node, merged, plain])
    assert "sent: 3 of 6 shown settled" in caplog.text
    caplog.clear()
    assert after.clear_settled() == 0  # said once, and so logged once
    assert "3 shown, none settled" in caplog.text
    after.clear_settled()
    assert caplog.text.count("3 shown, none settled") == 1  # the same decision again: not logged again


def test_a_device_a_push_skipped_keeps_its_settled_notifications_to_clear() -> None:
    """A finished turn goes only to devices that take finished turns; the settled sessions it names are
    forgotten only for those. Another device still shows them, and its clearing push takes them away."""
    sender = FakeSender()
    directory = Directory(asking("a"), asking("c"), session(id="b", unread=True))
    phone = Subscribe(**SUB)
    desk = Subscribe(**{**SUB, "endpoint": "https://push.example/desk", "done": False})
    subs = Subscriptions(phone, desk)
    service = PushService(subs, sender, directory, "hub", lambda _: True)  # type: ignore[arg-type]
    assert service.notify("a") == 2 and service.notify("c") == 2

    directory.now["a"] = session(id="a")  # answered
    assert service.notify_done("b") == 1  # the phone only, naming "a"
    assert json.loads(sender.sent[-1][1])["settled"] == ["a"]

    assert service.clear_settled() == 1  # the desk still shows "a" (and "c"): told now
    endpoint, payload = sender.sent[-1]
    clear = json.loads(payload)
    assert endpoint == subs.subs[1].endpoint and clear["kind"] == "clear" and clear["settled"] == ["a"]


def test_visible_push_retries_only_notifications_sent_to_that_subscription(tmp_path, monkeypatch) -> None:
    from muxtower.infra.db import Database
    from muxtower.notify.repository import SqliteShownStore

    now = 100.0
    monkeypatch.setattr("muxtower.notify.service.time.time", lambda: now)
    db = Database(tmp_path / "push.db")
    db.migrate()
    store = SqliteShownStore(db)
    sender = FakeSender()
    directory = Directory(asking("a"), session(id="b", unread=True))
    phone = Subscribe(**SUB)
    desk = Subscribe(**{**SUB, "endpoint": "https://push.example/desk", "done": False})
    subs = Subscriptions(phone, desk)
    service = PushService(subs, sender, directory, "hub", lambda _: True, store)  # type: ignore[arg-type]
    assert service.notify("a") == 2
    assert service.notify_done("b") == 1
    directory.now["b"] = session(id="b")
    now += 1
    assert service.clear_settled() == 1  # the phone may hold this clear if "a" was dismissed

    service = PushService(subs, sender, directory, "hub", lambda _: True, store)  # type: ignore[arg-type]
    for _ in range(2):
        assert service.notify_interrupted(1) == 2
        assert [json.loads(payload)["settled"] for _, payload in sender.sent[-2:]] == [["b"], []]

    now += 86_401
    assert service.notify_interrupted(1) == 2
    assert [json.loads(payload)["settled"] for _, payload in sender.sent[-2:]] == [[], []]


def test_visible_push_fits_long_settled_ids_in_newest_first_order(monkeypatch) -> None:
    ids = [f"{'node-' * 18}~{i}" for i in range(64)]
    now = iter(range(100, 1000))
    monkeypatch.setattr("muxtower.notify.service.time.time", lambda: next(now))
    sender = FakeSender()
    directory = Directory(*(asking(sid) for sid in ids))
    service = PushService(Subscriptions(Subscribe(**SUB)), sender, directory, "hub", lambda _: True)  # type: ignore[arg-type]
    for sid in ids:
        assert service.notify(sid) == 1
    directory.now.clear()

    assert service.notify_plan("🟢" * 80, "🟢" * 300) == 1
    wire = sender.sent[-1][1]
    settled = json.loads(wire)["settled"]
    assert len(wire.encode()) <= 3993
    assert 0 < len(settled) < len(ids)
    assert settled == ids[::-1][: len(settled)]


def test_payload_refusal_keeps_subscription_and_pending_clear(tmp_path, monkeypatch) -> None:
    from pywebpush import WebPushException
    from requests import Response

    from muxtower.notify.webpush_sender import WebPushSender

    response = Response()
    response.status_code = 413

    def refuse(**kwargs):
        raise WebPushException("Payload Too Large", response=response)

    monkeypatch.setattr("muxtower.notify.webpush_sender.webpush", refuse)
    sender = FakeSender()
    directory = Directory(asking("a"), asking("b"))
    subs = Subscriptions(Subscribe(**SUB))
    service = PushService(subs, sender, directory, "hub", lambda _: True)  # type: ignore[arg-type]
    assert service.notify("a") == service.notify("b") == 1
    directory.now.pop("b")
    service.sender = WebPushSender(tmp_path)
    assert service.notify_plan("Plan", "Limited") == 0
    assert service.clear_settled() == 0
    assert len(subs.list()) == 1

    service.sender = sender
    assert service.clear_settled() == 1
    assert json.loads(sender.sent[-1][1])["settled"] == ["b"]


def test_a_clear_in_flight_keeps_the_new_notification_for_that_session(monkeypatch) -> None:
    from muxtower.notify.ports import SendResult, StoredSubscription

    now = 100.0
    monkeypatch.setattr("muxtower.notify.service.time.time", lambda: now)
    sender = FakeSender()
    directory = Directory(asking("a"), asking("b"))
    subs = Subscriptions(Subscribe(**SUB))
    service = PushService(subs, sender, directory, "hub", lambda _: True)  # type: ignore[arg-type]
    assert service.notify("a") == service.notify("b") == 1
    directory.now["b"] = session(id="b")

    send = sender.send

    def in_flight(sub: StoredSubscription, wire: str) -> SendResult:
        nonlocal now
        payload = json.loads(wire)
        if payload["kind"] == "clear":
            now += 1
            directory.now["b"] = asking("b")
            assert service.notify("b") == 1
            newer = json.loads(sender.sent[-1][1])
            assert newer["sent_at"] > payload["sent_at"]
        return send(sub, wire)

    now += 1
    with monkeypatch.context() as patch:
        patch.setattr(sender, "send", in_flight)
        assert service.clear_settled() == 1

    now += 1
    directory.now["b"] = session(id="b")
    assert service.clear_settled() == 1
    assert json.loads(sender.sent[-1][1])["settled"] == ["b"]


def test_connection_error_keeps_pending_clear_and_sends_to_next_subscription(tmp_path, monkeypatch, caplog) -> None:
    from requests.exceptions import ConnectionError

    from muxtower.notify.webpush_sender import WebPushSender

    first = Subscribe(**SUB)
    second = Subscribe(**{**SUB, "endpoint": "https://push.example/second"})
    accepted: list[str] = []

    def send(*, subscription_info, **kwargs):
        endpoint = subscription_info["endpoint"]
        if endpoint == first.endpoint:
            raise ConnectionError(f"Could not connect to {endpoint}")
        accepted.append(endpoint)

    monkeypatch.setattr("muxtower.notify.webpush_sender.webpush", send)
    sender = FakeSender()
    directory = Directory(asking("a"), asking("b"))
    subs = Subscriptions(first, second)
    service = PushService(subs, sender, directory, "hub", lambda _: True)  # type: ignore[arg-type]
    assert service.notify("a") == service.notify("b") == 2
    directory.now.pop("b")

    service.sender = WebPushSender(tmp_path)
    assert service.notify_plan("Plan", "Limited") == 1
    assert accepted == [second.endpoint]
    assert len(subs.list()) == 2
    assert "ConnectionError" in caplog.text
    assert first.endpoint not in caplog.text

    service.sender = sender
    assert service.clear_settled() == 1
    endpoint, wire = sender.sent[-1]
    assert endpoint == first.endpoint
    assert json.loads(wire)["settled"] == ["b"]


def test_the_daemons_own_notices_are_remembered_and_named_once_settled(caplog) -> None:  # type: ignore[no-untyped-def]
    """Login, plan usage, recovery, an Inbox item, a trigger: each kept as shown per subscription, under the
    tag the app shows it by (after the daemon's ref), and named for clearing once its condition says so."""
    import logging

    sender = FakeSender()
    directory = Directory(asking("a"))
    service = PushService(Subscriptions(Subscribe(**SUB)), sender, directory, "hub", lambda _: True)  # type: ignore[arg-type]
    state = {"login": False, "plan": False, "recovery": False, "inbox": set[str](), "trigger": set[str]()}
    service.notices = {
        "login": lambda _about, _at: state["login"],
        "plan_usage": lambda _about, _at: state["plan"],
        "recovery": lambda _about, _at: state["recovery"],
        "inbox": lambda about, _at: about in state["inbox"],  # type: ignore[operator]
        "trigger": lambda about, _at: about in state["trigger"],  # type: ignore[operator]
    }
    assert service.notify_login_expired() == 1
    assert service.notify_plan("Claude limited until 14:00", "…") == 1
    assert service.notify_interrupted(2) == 1
    assert service.notify_inbox("Due: x", "x", 7) == 1
    assert service.notify_trigger("deal-watch", "news") == 1
    assert service.notify("a") == 1
    assert service.clear_settled() == 0  # none settled

    state["login"] = True
    state["inbox"] = {"7"}
    state["trigger"] = {"deal-watch"}
    caplog.set_level(logging.INFO, "muxtower.push")
    assert service.clear_settled() == 1
    clear = json.loads(sender.sent[-1][1])
    assert clear["kind"] == "clear" and sorted(clear["settled"]) == ["inbox:7", "login", "trigger:deal-watch"]
    assert "deal-watch" not in caplog.text  # the owner's words stay out of the log

    state["plan"] = state["recovery"] = True
    assert service.notify("a") == 1  # a push of its own names them
    assert sorted(json.loads(sender.sent[-1][1])["settled"]) == [
        "inbox:7", "login", "plan_usage", "recovery", "trigger:deal-watch",
    ]  # fmt: skip


def test_a_notice_without_a_condition_or_whose_check_fails_is_never_settled() -> None:
    sender = FakeSender()
    service = PushService(Subscriptions(Subscribe(**SUB)), sender, Directory(), "hub", lambda _: True)  # type: ignore[arg-type]

    def broken(_about: str, _at: float) -> bool:
        raise RuntimeError("database locked")

    service.notices = {"inbox": broken}
    assert service.notify_login_expired() == 1 and service.notify_inbox("Due: x", "x", 3) == 1
    assert service.clear_settled() == 0  # "login" is no session gone: it has no condition here


def test_each_plan_account_has_its_own_notice_and_an_older_apps_one_goes_once_none_is_limited() -> None:
    sender = FakeSender()
    service = PushService(Subscriptions(Subscribe(**SUB)), sender, Directory(asking("a")), "hub", lambda _: True)  # type: ignore[arg-type]
    limited = {"claude:k1", "claude:k2"}
    service.notices = {"plan_usage": lambda about, _at: not (limited if not about else limited & {about})}
    assert service.notify_plan("Claude limited until 14:00", "…", "claude:k1") == 1
    sent = json.loads(sender.sent[-1][1])
    assert (sent["kind"], sent["plan_account"]) == ("plan_usage", "claude:k1")
    assert service.notify_plan("Claude (Work) limited until 14:00", "…", "claude:k2") == 1
    assert service.clear_settled() == 0
    limited.discard("claude:k1")
    assert service.clear_settled() == 1
    assert json.loads(sender.sent[-1][1])["settled"] == ["plan_usage:claude:k1"]  # the other stays
    limited.clear()
    assert service.notify("a") == 1
    named = json.loads(sender.sent[-1][1])["settled"]
    assert {"plan_usage", "plan_usage:claude:k2"} <= set(named)  # (k1's clear is said again, as any clear is)
