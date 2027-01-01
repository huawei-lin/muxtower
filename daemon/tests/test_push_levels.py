"""Which pushes a session sends, as the owner set it (`NotifyLevel`)."""

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.infra.bus import EventBus
from muxtower.notify.models import Subscribe
from muxtower.notify.ports import StoredSubscription
from muxtower.notify.service import PushService
from muxtower.runtimes.models import AgentState, Option
from muxtower.runtimes.spec import PermissionNotify, load_runtimes
from muxtower.sessions.models import NotifyLevel, PendingAction, Session, StateSource, TurnSummary
from tests import screens
from tests.fakes import FakeTmux
from tests.test_notify_text import session
from tests.test_push import SUB, FakeSender

WAITING = TurnSummary(status="need_input", detail="4 drafts ready", needs="Fill in the contacts")
QUIET = TurnSummary(status="review_ready", detail="No new messages; checking again at 23:41")


class Subscriptions:
    def __init__(self, *subs: Subscribe) -> None:
        self.subs = [
            StoredSubscription(
                id=str(i),
                client_ref=s.client_ref,
                states=s.states,
                done=s.done,
                muted=s.muted,
                endpoint=s.endpoint,
                p256dh=s.keys.p256dh,
                auth=s.keys.auth,
                device="phone",
            )  # fmt: skip
            for i, s in enumerate(subs)
        ]

    def list(self) -> list[StoredSubscription]:
        return self.subs

    def delete(self, sub_id: str) -> bool:
        return False


class Directory:
    """The one session, as it is now."""

    marks = None

    def __init__(self, now: Session) -> None:
        self.now = now

    def find(self, session_id: str) -> Session | None:
        return self.now


def push(
    now: Session,
    *subs: Subscribe,
    permission_notify: dict[tuple[str, str], PermissionNotify] | None = None,
) -> tuple[PushService, FakeSender, Directory]:
    sender, directory = FakeSender(), Directory(now)
    table = permission_notify or {}

    def lookup(runtime: str, mode: str | None) -> PermissionNotify:
        return table.get((runtime, mode or ""), "always")

    service = PushService(
        Subscriptions(*(subs or (Subscribe(**SUB),))),
        sender,
        directory,  # type: ignore[arg-type]
        "hub",
        lambda _: True,
        permission_notify=lookup,
    )
    return service, sender, directory


def test_off_sends_nothing() -> None:
    asking = session(
        notify=NotifyLevel.OFF, state=AgentState.NEEDS_PERMISSION, needs_attention=True,
        pending=PendingAction(state=AgentState.NEEDS_PERMISSION, tool_name="Bash"),
    )  # fmt: skip
    service, sender, directory = push(asking)
    assert service.notify("s1") == 0
    directory.now = session(notify=NotifyLevel.OFF, summary=WAITING)
    assert service.notify_done("s1") == 0
    assert sender.sent == []


def test_needs_sends_prompts_and_never_a_finished_turn() -> None:
    # Only real attention: a turn whose summary has a question (a teammate's report ends with one) is no prompt.
    asking = session(
        notify=NotifyLevel.NEEDS, state=AgentState.NEEDS_ANSWER, needs_attention=True,
        pending=PendingAction(state=AgentState.NEEDS_ANSWER, detail="Which branch?"),
    )  # fmt: skip
    service, sender, directory = push(asking)
    assert service.notify("s1") == 1
    directory.now = session(
        notify=NotifyLevel.NEEDS, state=AgentState.NEEDS_PERMISSION, needs_attention=True,
        pending=PendingAction(state=AgentState.NEEDS_PERMISSION, tool_name="Bash", detail="npm test"),
    )  # fmt: skip
    assert service.notify("s1") == 1
    for summary in (WAITING, QUIET, TurnSummary(status="need_input", needs="Shall I release it?"), None):
        directory.now = session(notify=NotifyLevel.NEEDS, summary=summary)
        assert service.notify_done("s1") == 0
    assert len(sender.sent) == 2


def test_all_sends_finished_turns_to_the_devices_that_take_them() -> None:
    takes, skips = Subscribe(**SUB), Subscribe(**{**SUB, "endpoint": SUB["endpoint"] + "2", "done": False})
    service, sender, _ = push(session(summary=WAITING), takes, skips)
    assert service.notify_done("s1") == 1  # the one device that takes finished turns
    assert "Done, waiting for you: Fill in the contacts" in sender.sent[-1][1]


def test_a_finished_turn_is_sent_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    service, sender, _ = push(session(summary=TurnSummary(status="working")))
    asyncio.run(asyncio.wait_for(service._finished("s1"), 1))
    assert len(sender.sent) == 1


def test_the_level_is_set_per_session_and_kept(app: FastAPI, client: TestClient, auth: dict[str, str],
                                                tmux: FakeTmux) -> None:  # fmt: skip
    tmux.add_pane("default", "work", "claude").screen = screens.IDLE
    app.state.monitor.tick()
    (listed,) = client.get("/v1/sessions", headers=auth).json()
    assert listed["notify"] == "all"
    put = client.put(f"/v1/sessions/{listed['id']}/notify", json={"level": "needs"}, headers=auth)
    assert put.status_code == 200 and put.json()["notify"] == "needs"
    assert client.get("/v1/sessions", headers=auth).json()[0]["notify"] == "needs"
    assert app.state.directory.marks.repo.load()[listed["id"]].notify == "needs"  # in SQLite
    assert client.put(f"/v1/sessions/{listed['id']}/notify", json={"level": "loud"}, headers=auth).status_code == 422


def _shipped_policy_map() -> dict[tuple[str, str], PermissionNotify]:
    runtimes = load_runtimes(None)
    return {
        (name, mode.id): mode.permission_notify for name, rt in runtimes.items() for mode in rt.config.permission_modes
    }


@pytest.mark.parametrize(
    ("runtime", "mode"),
    [
        ("claude-code", "bypassPermissions"),
        ("claude-code", "dontAsk"),
        ("codex", "full-access"),
        ("codex", "full-auto"),
        ("antigravity", "bypass"),
    ],
)
def test_skip_permission_modes_suppress_mid_turn_permissions_but_keep_other_alerts(runtime: str, mode: str) -> None:
    policies = _shipped_policy_map()
    assert policies[(runtime, mode)] == "skip"
    perm = session(
        runtime=runtime,
        permission_mode=mode,
        state=AgentState.NEEDS_PERMISSION,
        needs_attention=True,
        pending=PendingAction(state=AgentState.NEEDS_PERMISSION, tool_name="Bash", detail="ls"),
    )
    service, sender, directory = push(perm, permission_notify=policies)
    assert service.notify("s1") == 0
    assert sender.sent == []

    # Non-permission attention states (questions, trust, plan review, error) still alert.
    for state in (AgentState.NEEDS_ANSWER, AgentState.NEEDS_TRUST, AgentState.PLAN_REVIEW, AgentState.ERROR):
        directory.now = session(
            runtime=runtime,
            permission_mode=mode,
            state=state,
            needs_attention=True,
            pending=PendingAction(state=state, detail="needs decision"),
        )
        assert service.notify("s1") == 1
    assert len(sender.sent) == 4


def test_hidden_and_watched_sessions_suppress_attention_pushes(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    sender = FakeSender()
    app.state.push.sender = sender
    client.post("/v1/push/subscriptions", json=SUB, headers=auth)

    # Hidden session suppresses attention push.
    hidden = session(
        hidden=True,
        state=AgentState.NEEDS_ANSWER,
        needs_attention=True,
        pending=PendingAction(state=AgentState.NEEDS_ANSWER, detail="hidden?"),
    )
    svc, fake, _ = push(hidden)
    assert svc.notify("s1") == 0
    assert fake.sent == []

    # Actively watched session (marked read within WATCHING_SECONDS) suppresses attention push across runtimes.
    tmux.add_pane("default", "claude-work", "claude").screen = screens.QUESTION
    tmux.add_pane("default", "codex-work", "codex").screen = screens.QUESTION
    app.state.monitor.tick()
    for listed in app.state.directory.list():
        client.post(f"/v1/sessions/{listed.id}/read", json={}, headers=auth)
        assert app.state.push.notify(listed.id) == 0
    assert sender.sent == []


def test_auto_approve_suppresses_immediate_permission_push_and_falls_back_only_if_stuck() -> None:
    async def scenario() -> None:
        bus = EventBus()
        perm = session(
            runtime="antigravity",
            auto_approve=True,
            state=AgentState.NEEDS_PERMISSION,
            needs_attention=True,
            pending=PendingAction(state=AgentState.NEEDS_PERMISSION, tool_name="Bash", detail="pytest"),
        )
        service, sender, directory = push(perm, permission_notify=_shipped_policy_map())
        service.auto_approve_grace = 0.08
        assert service.notify("s1") == 0  # direct call suppresses while auto_approve is active

        loop = asyncio.create_task(service.run_loop(bus))
        try:
            # AutoApprover clears the prompt before grace expires -> zero pushes.
            bus.publish("attention:s1", None)
            await asyncio.sleep(0.02)
            directory.now = session(runtime="antigravity", auto_approve=True, state=AgentState.BUSY)
            bus.publish("sessions", None)
            await asyncio.sleep(0.1)
            assert sender.sent == []

            # AutoApprover fails to clear -> fallback push fires once after grace expires.
            directory.now = perm
            bus.publish("attention:s1", None)
            await asyncio.sleep(0.14)
            assert len(sender.sent) == 1

            # Questions still notify immediately even with auto_approve enabled.
            directory.now = session(
                runtime="antigravity",
                auto_approve=True,
                state=AgentState.NEEDS_ANSWER,
                needs_attention=True,
                pending=PendingAction(state=AgentState.NEEDS_ANSWER, detail="Which option?"),
            )
            bus.publish("attention:s1", None)
            await asyncio.sleep(0.03)
            assert len(sender.sent) == 2
        finally:
            loop.cancel()
            with pytest.raises(asyncio.CancelledError):
                await loop

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("runtime", "mode"),
    [
        ("codex", "approve-for-me"),
        ("claude-code", "auto"),
        ("antigravity", "auto"),
    ],
)
def test_defer_permission_modes_silence_transient_hooks_and_alert_when_genuinely_blocked(
    runtime: str, mode: str
) -> None:
    async def scenario() -> None:
        policies = _shipped_policy_map()
        assert policies[(runtime, mode)] == "defer"
        bus = EventBus()
        hook_perm = session(
            runtime=runtime,
            permission_mode=mode,
            state=AgentState.NEEDS_PERMISSION,
            state_source=StateSource.HOOK,
            needs_attention=True,
            pending=PendingAction(state=AgentState.NEEDS_PERMISSION, tool_name="Bash", detail="cmd 1"),
        )
        service, sender, directory = push(hook_perm, permission_notify=policies)
        service.permission_debounce = 0.03
        service.auto_mode_grace = 0.10

        loop = asyncio.create_task(service.run_loop(bus))
        try:
            # Back-to-back transient PermissionRequest hooks that auto-clear must never push or bleed timers.
            bus.publish("attention:s1", None)
            await asyncio.sleep(0.04)
            directory.now = session(runtime=runtime, permission_mode=mode, state=AgentState.BUSY)
            bus.publish("sessions", None)
            await asyncio.sleep(0.02)
            directory.now = hook_perm.model_copy(
                update={"pending": PendingAction(state=AgentState.NEEDS_PERMISSION, tool_name="Bash", detail="cmd 2")}
            )
            bus.publish("attention:s1", None)
            await asyncio.sleep(0.04)
            directory.now = session(runtime=runtime, permission_mode=mode, state=AgentState.BUSY)
            bus.publish("sessions", None)
            await asyncio.sleep(0.12)
            assert sender.sent == []

            # A real escalated prompt with interactive screen options pushes quickly after short debounce.
            directory.now = session(
                runtime=runtime,
                permission_mode=mode,
                state=AgentState.NEEDS_PERMISSION,
                state_source=StateSource.SCREEN,
                needs_attention=True,
                pending=PendingAction(
                    state=AgentState.NEEDS_PERMISSION,
                    tool_name="Bash",
                    detail="rm -rf /tmp/foo",
                    options=[Option(key="1", label="Yes"), Option(key="2", label="No")],
                ),
            )
            bus.publish("attention:s1", None)
            await asyncio.sleep(0.06)
            assert len(sender.sent) == 1

            # A hook-only prompt that genuinely stays blocked past auto_mode_grace also pushes.
            directory.now = hook_perm
            bus.publish("attention:s1", None)
            await asyncio.sleep(0.14)
            assert len(sender.sent) == 2
        finally:
            loop.cancel()
            with pytest.raises(asyncio.CancelledError):
                await loop

    asyncio.run(scenario())


@pytest.mark.parametrize("runtime", ["claude-code", "codex", "antigravity", "opencode"])
def test_manual_permission_debounce_filters_transient_flickers_across_all_runtimes(runtime: str) -> None:
    async def scenario() -> None:
        bus = EventBus()
        perm = session(
            runtime=runtime,
            state=AgentState.NEEDS_PERMISSION,
            needs_attention=True,
            pending=PendingAction(state=AgentState.NEEDS_PERMISSION, tool_name="Bash", detail="git status"),
        )
        service, sender, directory = push(perm, permission_notify=_shipped_policy_map())
        service.permission_debounce = 0.06

        loop = asyncio.create_task(service.run_loop(bus))
        try:
            # Clears within debounce window -> suppressed.
            bus.publish("attention:s1", None)
            await asyncio.sleep(0.02)
            directory.now = session(runtime=runtime, state=AgentState.BUSY)
            bus.publish("sessions", None)
            await asyncio.sleep(0.08)
            assert sender.sent == []

            # Persists past debounce -> pushes once.
            directory.now = perm
            bus.publish("attention:s1", None)
            await asyncio.sleep(0.10)
            assert len(sender.sent) == 1
        finally:
            loop.cancel()
            with pytest.raises(asyncio.CancelledError):
                await loop

    asyncio.run(scenario())
