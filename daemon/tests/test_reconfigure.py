"""Mid-session launch option reconfiguration (permission mode, model, effort, extra args) across runtimes,
sleeping sessions, busy guards, failure rollback, and Hub->Node proxying."""

from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.hooks.events import HookEvent, apply_event
from muxtower.nodes.protocol import PROTOCOL, supports
from muxtower.sessions.models import CreateSession, ReconfigureSession
from tests import screens
from tests.fakes import FakeTmux

CLAUDE_ID = "11111111-1111-4111-8111-111111111111"
CODEX_ID = "01a290fc-4e51-7490-9aa2-a3f12217ec84"
AGY_ID = "22222222-2222-4222-8222-222222222222"
OPENCODE_ID = "ses_opencode_123"


@pytest.mark.parametrize(
    ("runtime", "agent_id", "initial_mode", "next_mode", "next_model", "next_effort", "expected_tokens"),
    [
        (
            "claude-code",
            CLAUDE_ID,
            "plan",
            "bypassPermissions",
            "claude-opus-5-5",
            "max",
            [
                "--permission-mode",
                "bypassPermissions",
                "--model",
                "claude-opus-5-5",
                "--effort",
                "max",
                "--resume",
                CLAUDE_ID,
            ],
        ),
        (
            "codex",
            CODEX_ID,
            "untrusted",
            "full-access",
            "gpt-6.3-astra",
            "high",
            [
                "--dangerously-bypass-approvals-and-sandbox",
                "--model",
                "gpt-6.3-astra",
                "-c",
                "model_reasoning_effort=high",
                "resume",
                CODEX_ID,
            ],
        ),
        (
            "antigravity",
            AGY_ID,
            "plan",
            "bypass",
            "gemini-4-neon-high",
            "xhigh",
            [
                "--dangerously-skip-permissions",
                "--model",
                "gemini-4-neon-high",
                "--effort",
                "xhigh",
                "--conversation",
                AGY_ID,
            ],
        ),
        (
            "opencode",
            OPENCODE_ID,
            None,
            None,
            "anthropic/claude-sonnet-4-6",
            None,
            ["--model", "anthropic/claude-sonnet-4-6", "--session", OPENCODE_ID],
        ),
    ],
)
def test_reconfigure_restarts_in_place_across_all_runtimes(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    runtime: str,
    agent_id: str,
    initial_mode: str | None,
    next_mode: str | None,
    next_model: str,
    next_effort: str | None,
    expected_tokens: list[str],
) -> None:
    created = app.state.sessions.create(
        CreateSession(runtime=runtime, cwd=str(tmp_path), name="Work thread", permission_mode=initial_mode)
    )
    record = app.state.sessions.record(created.id)
    record.agent_id = agent_id
    app.state.sessions.repo.upsert(record)
    app.state.sessions.live_of(created.id).hook = apply_event(None, HookEvent(hook_event_name="Stop"))

    before = client.get(f"/v1/sessions/{created.id}", headers=auth).json()
    assert before["capabilities"]["reconfigure"] is True

    body: dict[str, object] = {"model": next_model}
    if next_mode is not None:
        body["permission_mode"] = next_mode
    if next_effort is not None:
        body["effort"] = next_effort

    resp = client.post(f"/v1/sessions/{created.id}/reconfigure", json=body, headers=auth)
    assert resp.status_code == 200, resp.text
    updated = resp.json()
    assert updated["id"] == created.id
    assert updated["name"] == "Work thread"
    assert updated["permission_mode"] == next_mode
    assert updated["model"] == next_model
    assert updated["effort"] == next_effort

    pane = next(p for p in tmux.panes.values() if p.info.session_name == updated["tmux_session"])
    for token in expected_tokens:
        assert token in pane.command, f"missing {token!r} in {pane.command!r}"


def test_reconfigure_rejects_busy_session_and_preserves_extra_args_and_sleep_update(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    created = app.state.sessions.create(
        CreateSession(
            runtime="claude-code",
            cwd=str(tmp_path),
            permission_mode="default",
            model="sonnet",
            effort="medium",
            args=["--verbose"],
        )
    )
    record = app.state.sessions.record(created.id)
    record.agent_id = CLAUDE_ID
    app.state.sessions.repo.upsert(record)

    # Busy session cannot be restarted mid-turn.
    app.state.sessions.live_of(created.id).hook = apply_event(None, HookEvent(hook_event_name="PreToolUse"))
    busy = client.post(f"/v1/sessions/{created.id}/reconfigure", json={"permission_mode": "auto"}, headers=auth)
    assert busy.status_code == 409

    # Once idle, changing permission_mode alone keeps model, effort, and extra args intact.
    app.state.sessions.live_of(created.id).hook = apply_event(None, HookEvent(hook_event_name="Stop"))
    ok = client.post(f"/v1/sessions/{created.id}/reconfigure", json={"permission_mode": "auto"}, headers=auth)
    assert ok.status_code == 200
    view = ok.json()
    assert view["permission_mode"] == "auto"
    assert view["model"] == "sonnet"
    assert view["effort"] == "medium"
    assert view["extra_args"] == ["--verbose"]

    # Sleeping session updates saved launch_args immediately without launching a tmux pane.
    pane_count_before = len(tmux.panes)
    rec = app.state.sessions.record(created.id)
    rec.sleeping = True
    rec.interrupted_at = rec.created_at
    app.state.sessions.repo.upsert(rec)
    slept = client.post(
        f"/v1/sessions/{created.id}/reconfigure",
        json={"permission_mode": "plan", "model": "opus", "effort": "high", "args": []},
        headers=auth,
    )
    assert slept.status_code == 200
    slept_view = slept.json()
    assert slept_view["sleeping"] is True
    assert slept_view["capabilities"]["reconfigure"] is True
    assert slept_view["permission_mode"] == "plan"
    assert slept_view["model"] == "opus"
    assert slept_view["effort"] == "high"
    assert slept_view["extra_args"] == []
    assert len(tmux.panes) == pane_count_before


def test_reconfigure_rollback_on_launch_failure_keeps_session_recoverable(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = app.state.sessions.create(
        CreateSession(runtime="codex", cwd=str(tmp_path), permission_mode="on-request", model="gpt-6.3-astra")
    )
    rec = app.state.sessions.record(created.id)
    rec.agent_id = CODEX_ID
    app.state.sessions.repo.upsert(rec)
    app.state.sessions.live_of(created.id).hook = apply_event(None, HookEvent(hook_event_name="Stop"))

    monkeypatch.setattr(tmux, "started", lambda _pane: "unknown flag --bogus")
    failed = client.post(f"/v1/sessions/{created.id}/reconfigure", json={"args": ["--bogus"]}, headers=auth)
    assert failed.status_code == 409
    kept = app.state.sessions.repo.get(created.id)
    assert kept is not None and kept.interrupted_at is not None
    # Original valid options are preserved on the interrupted record for recovery.
    assert kept.launch_args and "--bogus" not in kept.launch_args


def test_reconfigure_rejects_adopted_and_concierge_and_proxies_node_sessions(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    # Adopted pane cannot be reconfigured.
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.IDLE
    app.state.monitor.tick()
    (adopted,) = client.get("/v1/sessions", headers=auth).json()
    assert adopted["capabilities"]["reconfigure"] is False
    assert (
        client.post(
            f"/v1/sessions/{adopted['id']}/reconfigure", json={"permission_mode": "auto"}, headers=auth
        ).status_code
        == 409
    )

    # Node protocol gates reconfigure at protocol 11.
    assert PROTOCOL >= 11
    assert supports(11, "reconfigure") and not supports(10, "reconfigure")

    # Hub proxies reconfigure to remote node via ask_node.
    created = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path)))
    remote_view = app.state.directory.get(created.id).model_copy(update={"id": "box~abc123", "node": "box"})
    app.state.reconfigurer.node_online = lambda name: name == "box"
    called = Mock(return_value=remote_view.model_copy(update={"permission_mode": "auto"}))
    app.state.reconfigurer.ask_node = called
    app.state.directory.get = lambda sid: remote_view if sid == "box~abc123" else app.state.sessions.get(sid)  # type: ignore[method-assign]
    proxied = app.state.reconfigurer.reconfigure("box~abc123", ReconfigureSession(permission_mode="auto"))
    assert proxied.permission_mode == "auto"
    called.assert_called_once()
    assert called.call_args.args[:2] == ("box", "abc123")


def test_agy_reconfigure_and_sleeping_wake_preserve_explicit_mode_and_extra_args(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    created = app.state.sessions.create(CreateSession(runtime="antigravity", cwd=str(tmp_path), permission_mode="plan"))
    rec = app.state.sessions.record(created.id)
    rec.agent_id = AGY_ID
    app.state.sessions.repo.upsert(rec)
    app.state.sessions.live_of(created.id).hook = apply_event(None, HookEvent(hook_event_name="Stop"))

    # Live reconfigure preserves extra args (--sandbox, --add-dir) and explicit mode (auto).
    extra_dir = str(tmp_path / "extra")
    res = client.post(
        f"/v1/sessions/{created.id}/reconfigure",
        json={
            "permission_mode": "auto",
            "model": "gemini-4-neon-high",
            "effort": "xhigh",
            "args": ["--sandbox", "--add-dir", extra_dir],
        },
        headers=auth,
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["permission_mode"] == "auto"
    assert body["model"] == "gemini-4-neon-high"
    assert body["effort"] == "xhigh"
    assert body["extra_args"] == ["--sandbox", "--add-dir", extra_dir]
    pane = tmux.pane(app.state.sessions.record(created.id).pane)
    assert "--mode" in pane.argv and "auto" in pane.argv
    assert "--sandbox" in pane.argv and extra_dir in pane.argv

    # Sleeping session reconfigured to bypass keeps bypass + extra args when woken by owner.
    rec = app.state.sessions.record(created.id)
    rec.sleeping = True
    rec.interrupted_at = datetime.now(UTC)
    app.state.sessions.repo.upsert(rec)
    res2 = client.post(
        f"/v1/sessions/{created.id}/reconfigure",
        json={"permission_mode": "bypass", "args": ["--sandbox"]},
        headers=auth,
    )
    assert res2.status_code == 200, res2.text
    started = app.state.recovery.recover([created.id])
    assert len(started) == 1
    woken = tmux.pane(app.state.sessions.record(created.id).pane)
    assert "--dangerously-skip-permissions" in woken.argv
    assert "--sandbox" in woken.argv
    assert app.state.sessions.get(created.id).permission_mode == "bypass"
    assert app.state.sessions.get(created.id).extra_args == ["--sandbox"]
