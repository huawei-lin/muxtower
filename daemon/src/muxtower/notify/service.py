import asyncio
import hashlib
import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from itertools import count
from typing import Any, Literal, cast, get_args

from muxtower.infra.bus import EventBus
from muxtower.notify.models import MAX_PUSH_BYTES, PushPayload, Subscribe, Subscription
from muxtower.notify.ports import PushSender, ShownStore, StoredSubscription, SubscriptionRepository
from muxtower.notify.text import attention_text, done_text, interrupted_text, login_expired_text
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import PermissionNotify
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.models import NotifyLevel, Session, SessionRole, StateSource

logger = logging.getLogger("muxtower.push")


WATCHING_SECONDS = 45  # a client looked at the session this recently: someone is watching it
PERMISSION_DEBOUNCE_SECONDS = 2.0  # brief settle so transient permission flickers never push
AUTO_MODE_GRACE_SECONDS = 8.0  # defer-mode (e.g. approve-for-me / auto): wait for agent's own guardian
AUTO_APPROVE_GRACE_SECONDS = 12.0  # per-session auto_approve: wait for AutoApprover; fallback only if stuck
APPLE_PUSH = "push.apple.com"  # iOS and iPadOS: a push that shows nothing loses the subscription
CLEAR_SECONDS = 30.0  # how often settled notifications are taken away, all of a device's at once
NOTIFIED_KEPT = 64  # sessions remembered as notified about, for telling devices when they are settled
NOTIFIED_SECONDS = 86_400
CLEAR_LOG_SECONDS = 600.0  # a device's clearing decision is logged when it changes, else this often

NoticeKind = Literal[
    "login",
    "recovery",
    "trigger",
    "trigger_approval",
    "inbox",
    "plan_usage",
    "fresh_start",
    "ended",
    "team_trust",
    "undelivered",
]
NOTICES: frozenset[str] = frozenset(get_args(NoticeKind))
# Whether a notice of the daemon's own is settled: (what it is about, after `kind:`; when it was shown, epoch s).
NoticeSettled = Callable[[str, float], bool]


def notice_key(
    kind: NoticeKind,
    trigger: str | None = None,
    inbox_item: int | None = None,
    plan_account: str | None = None,
    session_id: str | None = None,
) -> str:
    """The key a notice of the daemon's own is remembered and named under: the tag the app shows it under,
    after the daemon's ref (`pushTag`), as a session's is its id. An older app closes it by that tag too."""
    if kind == "inbox" and inbox_item is not None:
        return f"inbox:{inbox_item}"
    if kind in ("trigger", "trigger_approval") and trigger:
        return f"{kind}:{trigger}"
    if kind == "plan_usage" and plan_account:
        return f"plan_usage:{plan_account}"
    if kind in ("fresh_start", "ended", "team_trust", "undelivered") and session_id:
        return f"{kind}:{session_id}"
    return kind


def _safe(keys: list[str]) -> str:
    """Keys for a log line: a trigger's without its name (the owner's words)."""
    return ", ".join(k.split(":")[0] if k.startswith(("trigger:", "trigger_approval:")) else k for k in keys) or "none"


class PushService:
    def __init__(
        self, repo: SubscriptionRepository, sender: PushSender, sessions: SessionDirectory, daemon_name: str,
        paired: Callable[[str], bool], store: ShownStore | None = None,
        permission_notify: Callable[[str, str | None], PermissionNotify] | None = None,
    ) -> None:  # fmt: skip
        self.repo = repo
        self.sender = sender
        self.sessions = sessions
        self.fresh_failed: Callable[[str, str], None] = lambda _sid, _why: None
        self.daemon_name = daemon_name
        self.paired = paired  # whether a device is still paired: a revoked one's subscriptions stop
        self._permission_notify: Callable[[str, str | None], PermissionNotify] = permission_notify or (
            lambda _runtime, _mode: "always"
        )
        self.permission_debounce = PERMISSION_DEBOUNCE_SECONDS
        self.auto_mode_grace = AUTO_MODE_GRACE_SECONDS
        self.auto_approve_grace = AUTO_APPROVE_GRACE_SECONDS
        # Per subscription: the sessions its device was last shown a notification of, not said settled since.
        self._shown: dict[str, dict[str, float]] = {}
        # Per subscription: previously named in a clear, eligible for retry on visible pushes.
        self._retry: dict[str, dict[str, float]] = {}
        self._lock = threading.Lock()  # pushes go out from worker threads
        # Kept over a restart (a daemon updated between a notification and its session being read would
        # otherwise never take it away): epoch seconds.
        self.store = store
        if store is not None:
            self._shown, self._retry = store.load()
        self._clear_logged: dict[str, tuple[str, float]] = {}  # per subscription: what was last logged, when
        # When each kind of the daemon's own notices is settled (set by the app); a kind without one never is.
        self.notices: dict[NoticeKind, NoticeSettled] = {}
        # Starts in flight (`starting`): per start, the sessions there when it began; and the sessions whose
        # alert waits for those starts to end.
        self._starts: dict[int, set[str]] = {}
        self._start_ids = count()
        self._parked: set[str] = set()

    def subscribe(self, body: Subscribe, device: str) -> Subscription:
        sub_id = hashlib.sha256(body.endpoint.encode()).hexdigest()[:24]
        self.repo.upsert(sub_id, body, device)
        return Subscription(id=sub_id, client_ref=body.client_ref, states=body.states, done=body.done, muted=body.muted)

    def unsubscribe(self, sub_id: str) -> bool:
        return self.repo.delete(sub_id)

    @contextmanager
    def starting(self) -> Iterator[None]:
        """A start that sets its session's pushes only once it runs (`mcp/session_tools.py`): its session
        can show a prompt (a folder to trust) before that, and its alert would go by the default level. Until
        the start ends, the alert of a session that was not there when it began waits; then it is decided by
        the level set meanwhile. Any session's: a node's is known here only once its start answers."""
        known = {s.id for s in self.sessions.list()}
        with self._lock:
            start = next(self._start_ids)
            self._starts[start] = known
        try:
            yield
        finally:
            with self._lock:
                del self._starts[start]
                free = {sid for sid in self._parked if not self._held(sid)}
                self._parked -= free
            for sid in sorted(free):
                try:
                    self.notify(sid)
                except Exception:
                    logger.exception("push dispatch failed")

    def _held(self, session_id: str) -> bool:
        """Under the lock: a start in flight began before this session was there."""
        return any(session_id not in known for known in self._starts.values())

    def _permission_policy(self, view: Session) -> PermissionNotify:
        return self._permission_notify(view.runtime, view.permission_mode)

    def _watching(self, session_id: str) -> bool:
        marks = getattr(self.sessions, "marks", None)
        if marks is None:
            return False
        check = getattr(marks, "viewed_within", marks.seen_within)
        return bool(check(session_id, WATCHING_SECONDS))

    def _attention_delay(self, view: Session) -> float | None:
        """How long to wait before pushing an attention alert for `view`, or None to suppress it."""
        if not view.needs_attention or view.notify == NotifyLevel.OFF or view.hidden or self._watching(view.id):
            return None
        if view.state != AgentState.NEEDS_PERMISSION:
            return 0.0
        policy = self._permission_policy(view)
        if policy == "skip":
            return None
        if view.auto_approve:
            return self.auto_approve_grace
        if policy == "defer":
            interactive = view.state_source == StateSource.SCREEN or bool(view.pending and view.pending.options)
            return self.permission_debounce if interactive else self.auto_mode_grace
        return self.permission_debounce

    def notify(self, session_id: str, *, allow_auto_approve_fallback: bool = False) -> int:
        """A session entered a state that needs the owner."""
        with self._lock:
            if self._held(session_id):
                self._parked.add(session_id)
                return 0
        view = self.sessions.find(session_id)
        if view is None or not view.needs_attention or view.notify == NotifyLevel.OFF:
            return 0
        if view.hidden or self._watching(session_id):
            return 0
        if view.state == AgentState.NEEDS_PERMISSION:
            if self._permission_policy(view) == "skip":
                return 0
            if view.auto_approve and not allow_auto_approve_fallback:
                return 0
        title, body = attention_text(view)
        return self._send(view, "attention", title, body, lambda sub: view.state in sub.states)

    def notify_done(self, session_id: str) -> int:
        """A session finished a turn: to devices that take finished turns (`done`), for a session set to all.
        Not for one set to notify only when it needs the owner: it does that through its prompts (approvals,
        questions, plans, trust, a message to deliver), never a finished turn. A turn's summary cannot say
        whom it asks (a teammate's report ends with a question too). Nor for one whose turns are read as they
        end (`auto_read`: its turn is settled already), the assistant (its replies are
        the conversation itself), a session someone is watching, or one the owner hid."""
        view = self.sessions.find(session_id)
        if view is None or view.needs_attention or view.state == AgentState.BUSY or view.role == SessionRole.CONCIERGE:
            return 0
        if view.notify != NotifyLevel.ALL or view.auto_read:
            return 0
        marks = self.sessions.marks
        if view.hidden or (marks and marks.seen_within(session_id, WATCHING_SECONDS)):
            return 0
        title, body = done_text(view)
        return self._send(view, "done", title, body, lambda sub: sub.done)

    def notify_interrupted(self, count: int) -> int:
        """A restart interrupted sessions here (`recovery/`): to every device, once per restart."""
        title, body = interrupted_text(self.daemon_name, count)
        return self._to_all("recovery", title, body)

    def notify_trigger(self, name: str, body: str) -> int:
        """A trigger's news (its event, or trouble with it): to every device; its newest replaces its last."""
        return self._to_all("trigger", f"Trigger {name}"[:80], body[:300], trigger=name)

    def notify_trigger_approval(self, name: str, title: str, body: str, session_id: str | None = None) -> int:
        """An agent made a trigger that waits for the owner's approval: to every device, one per trigger, opening
        the session that made it (`session_id`), where it is approved; it goes once the owner approved or rejected
        it, or it is gone (`notices.trigger_approval`)."""
        return self._to_all("trigger_approval", title[:80], body[:300], trigger=name, session_id=session_id)

    def notify_inbox(self, title: str, body: str, item_id: int) -> int:
        """An Inbox item fell due (a reminder, or a hand-off that went out or could not): to every device; one
        per item."""
        return self._to_all("inbox", title[:80], body[:300], inbox_item=item_id)

    def notify_plan(self, title: str, body: str, account: str | None = None) -> int:
        """A Claude or Codex plan is rate-limited (`subscriptions/`): to every device, once per limit, under
        that account's notice (`plan_usage:<account>`). An older app shows it under `plan_usage` instead, so
        that is kept as shown too, named once no account is limited (`notices.plan_usage`)."""
        return self._to_all("plan_usage", title[:80], body[:300], plan_account=account)

    def _to_all(
        self, kind: NoticeKind, title: str, body: str, trigger: str | None = None, inbox_item: int | None = None,
        plan_account: str | None = None, session_id: str | None = None,
    ) -> int:  # fmt: skip
        checked_at = time.time()
        key = notice_key(kind, trigger, inbox_item, plan_account, session_id)
        told: dict[str, list[str]] = {}
        for sub in self._paired():
            payload = PushPayload(
                client_ref=sub.client_ref,
                daemon_name=self.daemon_name,
                sent_at=checked_at,
                kind=kind,
                session_id=session_id,
                title=title,
                body=body,
                trigger=trigger,
                inbox_item=inbox_item,
                plan_account=plan_account,
            )
            if self._deliver(sub, payload, self._settled(sub.id, checked_at, key)):
                told[sub.id] = payload.settled
        if told:
            # Remembered as shown, like a session's, until it settles (`self.notices`) and a push names it.
            self._sent(told, key, checked_at)
            if key != kind:  # an older app shows it under the kind's own tag: that goes once it settles too
                self._sent({sub_id: [] for sub_id in told}, kind, checked_at)
        return len(told)

    def notify_fresh_start_failed(self, session_id: str, why: str) -> int:
        """A fresh start of a session did not get as far as its handover (`sessions/fresh_start.py`): to every
        device, opening that session; one per session (`notices.fresh_start`)."""
        try:
            self.fresh_failed(session_id, why)
        except Exception:
            logger.exception("could not tell the caller of a failed fresh start")
        view = self.sessions.find(session_id)
        name = view.name if view else session_id
        return self._to_all("fresh_start", f"Fresh start: {name}"[:80], why[:300], session_id=session_id)

    def notify_ended(self, session_id: str, title: str, body: str) -> int:
        """A session ended on its own for a reason the owner would not see (`notify/ended.py`): to every
        device, unless its pushes are off, or the owner archived it meanwhile (then it is no news)."""
        marks = getattr(self.sessions, "marks", None)
        if marks is not None and marks.get(session_id).notify == NotifyLevel.OFF:
            return 0
        if self.sessions.find(session_id) is not None:
            return 0  # still there: archived (kept), or listed again
        return self._to_all("ended", title[:80], body[:300], session_id=session_id)

    def notify_undelivered(self, session_id: str, title: str, body: str) -> int:
        """A team task to this session could not be delivered and its sender cannot be told (the owner's own: a
        device, a trigger, the Inbox; or a session gone): to every device, opening that session (`teams/tasks.py`);
        or events the concierge was never told were dropped (`concierge/`; no session: its own, when it has one)."""
        return self._to_all("undelivered", title[:80], body[:300], session_id=session_id or None)

    def notify_team_trusted(self, session_id: str, folder: str, project: str) -> int:
        """muxtower trusted a folder of the team's own repository for the owner (`teamtrust/`).
        Recorded in the audit log; no push notification is sent to avoid informational noise."""
        _ = (session_id, folder, project)
        return 0

    def notify_login_expired(self) -> int:
        """The Claude login this daemon reads Remote Control with stopped working: to every device, once
        (`RemoteControlSource` says so when it breaks, not on every poll)."""
        title, body = login_expired_text(self.daemon_name)
        return self._to_all("login", title, body)

    def _paired(self) -> list[StoredSubscription]:
        """Subscriptions of devices still paired; the others' are dropped."""
        paired = []
        for sub in self.repo.list():
            if sub.device is None or not self.paired(sub.device):
                logger.info("dropping the push subscription of %s: no longer paired", sub.device)
                self.repo.delete(sub.id)
            else:
                paired.append(sub)
        return paired

    def _settled(self, sub_id: str, checked_at: float, sending: str | None = None) -> list[str]:
        """Clear only notifications this subscription received. A prior push may have held them."""
        with self._lock:
            history = self._retry.get(sub_id, {}) | self._shown.get(sub_id, {})
        newest = sorted(history, key=history.__getitem__, reverse=True)
        return [
            sid
            for sid in newest
            if sid != sending
            and 0 < checked_at - history[sid] <= NOTIFIED_SECONDS
            and self._is_settled(sid, history[sid])
        ]

    def _send(
        self, view: Session, kind: Literal["attention", "done"], title: str, body: str,
        wants: Callable[[StoredSubscription], bool], remember: bool = True,
    ) -> int:  # fmt: skip
        checked_at = time.time()
        told: dict[str, list[str]] = {}  # what each subscription was told to clear
        for sub in self._paired():
            if not wants(sub) or view.id in sub.muted:
                continue
            payload = PushPayload(
                client_ref=sub.client_ref, daemon_name=self.daemon_name, sent_at=checked_at, session_id=view.id,
                session_name=view.name, state=view.state, kind=kind, title=title[:80], body=body[:300],
            )  # fmt: skip
            if self._deliver(sub, payload, self._settled(sub.id, checked_at, view.id)):
                told[sub.id] = payload.settled
                logger.info(
                    "pushed %s of %s to %s (%s); settled named: %s", kind, view.id, sub.device or "?", sub.id[:8],
                    _safe(payload.settled),
                )  # fmt: skip
        if told:
            self._sent(told, view.id, checked_at, remember=remember)
        return len(told)

    def _sent(self, told: dict[str, list[str]], key: str, checked_at: float, remember: bool = True) -> None:
        """A push under `key` went to these subscriptions, each told to clear what it names. Only where it
        went: a device this push skipped (it takes no finished turns, or mutes this session) still shows the
        settled ones, and its clearing push (`clear_settled`) takes them."""
        with self._lock:
            for sub_id, named in told.items():
                self._mark_clear_sent(sub_id, named, checked_at)
                if remember:
                    shown = self._shown.setdefault(sub_id, {})
                    retry = self._retry.get(sub_id, {})
                    if checked_at >= max(shown.get(key, 0), retry.get(key, 0)):
                        shown[key] = checked_at
                        retry.pop(key, None)
                else:
                    self._shown.get(sub_id, {}).pop(key, None)
                    self._retry.get(sub_id, {}).pop(key, None)
            self._save()

    def _deliver(self, sub: StoredSubscription, payload: PushPayload, settled: list[str]) -> bool:
        wire = payload.fit_settled(settled)
        if len(wire.encode()) > MAX_PUSH_BYTES:
            logger.warning("push to subscription %s exceeds the payload budget", sub.id)
            return False
        if payload.kind == "clear" and not payload.settled:
            return False
        result = self.sender.send(sub, wire)
        if result == "gone":
            self.repo.delete(sub.id)
        return result == "sent"

    def _mark_clear_sent(self, sub_id: str, settled: list[str], checked_at: float) -> None:
        """Under the lock: keep notifications recorded while this clear was in flight."""
        shown = self._shown.get(sub_id, {})
        for session_id in settled:
            notified_at = shown.get(session_id)
            if notified_at is not None and notified_at < checked_at:
                self._retry.setdefault(sub_id, {})[session_id] = shown.pop(session_id)

    def _save(self) -> None:
        """Under the lock: what is remembered, written down (a subscription gone is forgotten with it)."""
        live = {sub.id for sub in self.repo.list()}
        self._shown = {sub: shown for sub, shown in self._shown.items() if sub in live and shown}
        cutoff = time.time() - NOTIFIED_SECONDS
        retry = {}
        for sub_id, entries in self._retry.items():
            if sub_id in live and entries:
                newest = sorted(entries, key=entries.__getitem__, reverse=True)[:NOTIFIED_KEPT]
                recent = {sid: entries[sid] for sid in newest if entries[sid] >= cutoff}
                if recent:
                    retry[sub_id] = recent
        self._retry = retry
        if self.store is None:
            return
        try:
            self.store.save(self._shown, self._retry)
        except Exception:  # noqa: BLE001 - kept in memory all the same
            logger.exception("could not keep the notifications shown")

    def _log_clear(self, sub: StoredSubscription, decision: str) -> None:
        """A device's clearing decision, at INFO: when it changes, else every CLEAR_LOG_SECONDS."""
        now = time.monotonic()
        last = self._clear_logged.get(sub.id)
        if last is not None and last[0] == decision and now - last[1] < CLEAR_LOG_SECONDS:
            return
        self._clear_logged[sub.id] = (decision, now)
        logger.info("clearing notifications on %s (%s): %s", sub.device or "?", sub.id[:8], decision)

    def clear_settled(self) -> int:
        """Blocking. Takes away, on each device, the notifications that no longer matter: of sessions read,
        answered or gone since, and the daemon's own notices settled since (`self.notices`). A push must leave
        something on screen (Chrome shows a notice of its own when one does not; iOS revokes the
        subscription): the device's worker shows a quiet notice under each tag it clears before closing it,
        and where none of its notifications would stay it leaves one of those, saying they were cleared
        (`clearTags` in the app). Never to Apple's push service. Returns how many devices were told."""
        told = 0
        for sub in self._paired():
            if APPLE_PUSH in sub.endpoint:
                continue
            checked_at = time.time()
            with self._lock:
                shown = {sid: at for sid, at in self._shown.get(sub.id, {}).items() if at < checked_at}
            if not shown:
                self._log_clear(sub, "none shown")
                continue
            newest = sorted(shown, key=shown.__getitem__, reverse=True)
            settled = [sid for sid in newest if self._is_settled(sid, shown[sid])]
            # Which ones this daemon believes the device shows, to set against what the device logged
            # (`push-clear` diagnostics): ids only.
            believed = f"; shown: {_safe(list(shown))}"
            if not settled:
                self._log_clear(sub, f"{len(shown)} shown, none settled{believed}")
                continue
            payload = PushPayload(
                client_ref=sub.client_ref, daemon_name=self.daemon_name, sent_at=checked_at,
                kind="clear", title="", body="",
            )  # fmt: skip
            if not self._deliver(sub, payload, settled):
                continue
            told += 1
            count, names = f"{len(payload.settled)} of {len(shown)}", _safe(payload.settled)
            every = " (all: one stays, quiet)" if len(payload.settled) == len(shown) else ""
            self._log_clear(sub, f"sent: {count} shown settled ({names}){every}{believed}")
            with self._lock:
                self._mark_clear_sent(sub.id, payload.settled, checked_at)
                self._save()
        return told

    def _is_settled(self, key: str, shown_at: float) -> bool:
        kind, _, about = key.partition(":")
        if kind in NOTICES:
            check = self.notices.get(cast(NoticeKind, kind))
            try:
                return check is not None and check(about, shown_at)
            except Exception:  # noqa: BLE001 - not settled, said once each time
                logger.exception("could not tell whether the %s notice is settled", kind)
                return False
        view = self.sessions.find(key)
        return view is None or not (view.unread or view.needs_attention)

    async def _finished(self, session_id: str) -> None:
        try:
            await asyncio.to_thread(self.notify_done, session_id)
        except Exception:
            logger.exception("push dispatch failed")

    async def run_loop(self, bus: EventBus) -> None:
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("attention:*", queue)
        bus.subscribe("done:*", queue)
        bus.subscribe("sessions", queue)
        bus.subscribe("claude-login:*", queue)
        bus.subscribe("recovery:*", queue)
        bus.subscribe("fresh_start_failed:*", queue)
        bus.subscribe("ended:*", queue)
        bus.subscribe("team_trusted:*", queue)
        bus.subscribe("undelivered:*", queue)
        waiting: set[asyncio.Task[None]] = set()  # finished turns waiting for their summary
        # Deferred attention timers (debounce / auto-mode / auto-approve grace): sid -> (task, expected_state).
        pending_attention: dict[str, tuple[asyncio.Task[None], AgentState]] = {}

        def cancel_pending(session_id: str) -> None:
            entry = pending_attention.pop(session_id, None)
            if entry is not None:
                entry[0].cancel()

        def plan_attention(session_id: str) -> tuple[bool, float | None, AgentState | None, bool]:
            """Worker-thread snapshot: (held, delay, state, fallback_auto_approve)."""
            with self._lock:
                if self._held(session_id):
                    return True, None, None, False
            view = self.sessions.find(session_id)
            if view is None:
                return False, None, None, False
            return False, self._attention_delay(view), view.state, bool(view.auto_approve)

        async def dispatch_delayed(session_id: str, delay: float, expected: AgentState, fallback: bool) -> None:
            try:
                await asyncio.sleep(delay)
                view = await asyncio.to_thread(self.sessions.find, session_id)
                if view is None or view.state != expected:
                    return
                await asyncio.to_thread(self.notify, session_id, allow_auto_approve_fallback=fallback)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("push dispatch failed")
            finally:
                current = pending_attention.get(session_id)
                if current is not None and current[0] is asyncio.current_task():
                    pending_attention.pop(session_id, None)

        def stale_pending(entries: list[tuple[str, AgentState]]) -> list[str]:
            stale: list[str] = []
            for sid, expected in entries:
                view = self.sessions.find(sid)
                if view is None or not view.needs_attention or view.state != expected:
                    stale.append(sid)
            return stale

        # Do not send unsolicited background `kind="clear"` pushes every 30s: Chrome requires every push to
        # display a notification, which left persistent "Notifications cleared" ghost notices on screen.
        # Settled notifications are cleared piggybacked on real pushes and silently when the app is open.
        try:
            while True:
                topic, payload = await queue.get()
                if topic == "sessions":
                    if pending_attention:
                        snapshot = [(sid, expected) for sid, (_, expected) in pending_attention.items()]
                        for sid in await asyncio.to_thread(stale_pending, snapshot):
                            cancel_pending(sid)
                    continue
                kind, session_id = topic.split(":", 1)
                if kind == "recovery":
                    try:
                        await asyncio.to_thread(self.notify_interrupted, int(payload or 0))
                    except Exception:
                        logger.exception("push dispatch failed")
                    continue
                if kind == "fresh_start_failed":
                    try:
                        await asyncio.to_thread(self.notify_fresh_start_failed, session_id, str(payload or ""))
                    except Exception:
                        logger.exception("push dispatch failed")
                    continue
                if kind == "undelivered":
                    try:
                        title, body = payload
                        await asyncio.to_thread(self.notify_undelivered, session_id, str(title), str(body))
                    except Exception:
                        logger.exception("push dispatch failed")
                    continue
                if kind == "ended":
                    try:
                        title, body = payload
                        await asyncio.to_thread(self.notify_ended, session_id, str(title), str(body))
                    except Exception:
                        logger.exception("push dispatch failed")
                    continue
                if kind == "team_trusted":
                    told = payload if isinstance(payload, dict) else {}
                    try:
                        await asyncio.to_thread(
                            self.notify_team_trusted, session_id, str(told.get("folder")), str(told.get("project"))
                        )
                    except Exception:
                        logger.exception("push dispatch failed")
                    continue
                if kind == "claude-login":
                    try:
                        await asyncio.to_thread(self.notify_login_expired)
                    except Exception:
                        logger.exception("push dispatch failed")
                    continue
                if kind == "done":
                    task = asyncio.create_task(self._finished(session_id))
                    waiting.add(task)
                    task.add_done_callback(waiting.discard)
                    continue
                cancel_pending(session_id)
                try:
                    held, delay, state, fallback = await asyncio.to_thread(plan_attention, session_id)
                    if held or delay == 0.0:
                        await asyncio.to_thread(self.notify, session_id)
                    elif delay is not None and state is not None:
                        task = asyncio.create_task(dispatch_delayed(session_id, delay, state, fallback))
                        pending_attention[session_id] = (task, state)
                except Exception:
                    logger.exception("push dispatch failed")
        finally:
            for task, _ in pending_attention.values():
                task.cancel()
            if pending_attention:
                await asyncio.gather(*(task for task, _ in pending_attention.values()), return_exceptions=True)

    async def _clear_loop(self) -> None:
        """Every CLEAR_SECONDS: notifications that no longer matter, taken away where that is safe."""
        while True:
            await asyncio.sleep(CLEAR_SECONDS)
            try:
                await asyncio.to_thread(self.clear_settled)
            except Exception:
                logger.exception("clearing notifications failed")
