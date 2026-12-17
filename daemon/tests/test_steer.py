"""Global steer toggle (`sessions.steer`) and per-runtime `[busy_input]` submit shortcuts."""

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.live import HookState
from muxtower.terminal import service as terminal_service
from muxtower.terminal.models import SendInput
from tests import screens
from tests.fakes import FakePane, FakeTmux

CUSTOM_RUNTIME_TOML = """\
name = "custom-agent"
binary = "custom-agent"
default_state = "idle"
busy_stale_seconds = 60

[[rules]]
name = "login-code"
state = "needs_answer"
takes_text = true
login = true
replaces_prompt = true
pattern = 'Paste code below:'

[[rules]]
name = "working"
state = "busy"
pattern = 'esc to cancel'
last_lines = 10

[busy_input]
steer = [{ key = "M-m" }]
"""


def _pane(app: FastAPI, tmux: FakeTmux, agent: str, screen: str) -> tuple[FakePane, str]:
    pane = tmux.add_pane("default", "work", agent)
    pane.screen = screen
    app.state.monitor.tick()
    session_id = app.state.sessions.list()[-1].id
    return pane, session_id


def _set_hook(app: FastAPI, sid: str, state: AgentState) -> None:
    record = app.state.sessions.record(sid)
    live = app.state.sessions.live_of(sid)
    before = app.state.sessions.effective(record).state
    live.hook = HookState(state=state, at=time.monotonic())
    app.state.sessions.refresh(record, live, before)


def _set_steer(client: TestClient, auth: dict[str, str], enabled: bool) -> dict[str, Any]:
    res = client.patch("/v1/settings", json={"values": {"sessions.steer": enabled}}, headers=auth)
    assert res.status_code == 200
    return {s["key"]: s for s in res.json()["settings"]}["sessions.steer"]


def test_shipped_runtimes_declare_busy_input_and_overrides_inherit_it(tmp_path: Path) -> None:
    shipped = load_runtimes(None)
    assert shipped["claude-code"].config.busy_input is not None
    assert [s.key for s in shipped["claude-code"].config.busy_input.steer] == ["Enter", "C-x", "C-s"]
    assert shipped["claude-code"].config.busy_input.queue == []

    assert shipped["codex"].config.busy_input is not None
    assert [s.key for s in shipped["codex"].config.busy_input.queue] == ["Tab"]
    assert [s.key for s in shipped["codex"].config.busy_input.steer] == ["Enter"]

    assert shipped["opencode"].config.busy_input is None

    # An older user override file inherits `busy_input` automatically (`SHIPPED`).
    (tmp_path / "codex.toml").write_text('name = "codex"\nbinary = "codex"\n')
    overridden = load_runtimes(tmp_path)
    assert overridden["codex"].config.busy_input is not None
    assert [s.key for s in overridden["codex"].config.busy_input.queue] == ["Tab"]
    assert [s.key for s in overridden["codex"].config.busy_input.steer] == ["Enter"]


def test_claude_code_queues_by_default_and_steers_when_enabled(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(terminal_service.time, "sleep", lambda _: None)
    pane, sid = _pane(app, tmux, "claude", screens.BUSY_BOX)

    # Default (off): plain Enter queues in Claude Code.
    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "hold on", "enter": True}, headers=auth)
    assert res.status_code == 204
    assert pane.sent == [("text", "hold on"), ("key", "Enter")]

    # Global steer on: Enter then ctrl+x ctrl+s while busy.
    setting = _set_steer(client, auth, True)
    assert (setting["value"], setting["source"], setting["applies"], setting["hub_only"]) == (True, "app", "now", True)
    pane.sent.clear()
    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "use postgres", "enter": True}, headers=auth)
    assert res.status_code == 204
    assert pane.sent == [("text", "use postgres"), ("key", "Enter"), ("key", "C-x"), ("key", "C-s")]

    # Idle: always plain Enter even with steer on.
    pane.screen = screens.IDLE_BOX
    pane.sent.clear()
    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "next task", "enter": True}, headers=auth)
    assert res.status_code == 204
    assert pane.sent == [("text", "next task"), ("key", "Enter")]


def test_codex_tui_queues_with_tab_and_steers_with_enter(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(terminal_service.time, "sleep", lambda _: None)

    def faint(s: str) -> str:
        return s.replace("› Ask Codex to do anything", "› \x1b[2mAsk Codex to do anything\x1b[0m")

    pane, sid = _pane(app, tmux, "codex", screens.CODEX_WORKING)
    pane.ansi = faint(screens.CODEX_WORKING)

    # Default (queue): Tab queues in Codex TUI while working.
    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "later", "enter": True}, headers=auth)
    assert res.status_code == 204
    assert pane.sent == [("text", "later"), ("key", "Tab")]

    # Global steer on: Enter steers in Codex TUI while working.
    _set_steer(client, auth, True)
    pane.sent.clear()
    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "now", "enter": True}, headers=auth)
    assert res.status_code == 204
    assert pane.sent == [("text", "now"), ("key", "Enter")]

    # Idle: plain Enter even when global setting is queue (off).
    _set_steer(client, auth, False)
    pane.screen = screens.CODEX_IDLE
    pane.ansi = faint(screens.CODEX_IDLE)
    pane.sent.clear()
    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "start", "enter": True}, headers=auth)
    assert res.status_code == 204
    assert pane.sent == [("text", "start"), ("key", "Enter")]


def test_custom_runtime_steers_on_screen_or_hook_busy_and_guards_dialogs(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    runtimes_dir = tmp_path / "config" / "runtimes"
    runtimes_dir.mkdir(parents=True)
    (runtimes_dir / "custom-agent.toml").write_text(CUSTOM_RUNTIME_TOML)
    app = make_app()
    _, token = app.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {token}"}
    client = TestClient(app)

    pane, sid = _pane(app, tmux, "custom-agent", "Thinking... (esc to cancel)\n> ")

    # Default (queue): plain Enter.
    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "wait", "enter": True}, headers=auth)
    assert res.status_code == 204
    assert pane.sent == [("text", "wait"), ("key", "Enter")]

    # Explicit steer=True overrides global queue default.
    pane.sent.clear()
    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "now", "enter": True, "steer": True}, headers=auth)
    assert res.status_code == 204
    assert pane.sent == [("text", "now"), ("key", "M-m")]

    # Key-only input refuses `steer`.
    res = client.post(f"/v1/sessions/{sid}/input", json={"key": "Escape", "steer": True}, headers=auth)
    assert res.status_code == 422

    # Global steer on: hook reported busy even before spinner drew on screen.
    _set_steer(client, auth, True)
    pane.screen = "Done.\n> "
    _set_hook(app, sid, AgentState.BUSY)
    pane.sent.clear()
    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "interrupt step", "enter": True}, headers=auth)
    assert res.status_code == 204
    assert pane.sent == [("text", "interrupt step"), ("key", "M-m")]

    # Internal send_input (e.g. teammate tasks, concierge) is unaffected by global `sessions.steer`.
    pane.sent.clear()
    app.state.directory.send_input(sid, SendInput(text="team task", enter=True))
    assert pane.sent == [("text", "team task"), ("key", "Enter")]

    # Text dialog (takes_text) never sends steer keys even if a busy hook was set.
    pane.screen = "Paste code below:\n> "
    app.state.monitor.tick()
    pane.sent.clear()
    res = client.post(
        f"/v1/sessions/{sid}/input",
        json={"text": "123456", "enter": True, "dialog_rule": "login-code"},
        headers=auth,
    )
    assert res.status_code == 204
    assert pane.sent == [("text", "123456"), ("key", "Enter")]

    # Live state is read before typing, so a message containing "esc to cancel" sent to an idle pane sends Enter.
    _set_hook(app, sid, AgentState.IDLE)
    pane.screen = "Done.\n> "
    app.state.monitor.tick()
    pane.sent.clear()
    orig_send_text = tmux.send_text

    def echo_into_screen(target: Any, text: str) -> None:
        orig_send_text(target, text)
        pane.screen = pane.screen.replace("> ", f"> {text}")

    tmux.send_text = echo_into_screen  # type: ignore[method-assign]
    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "why esc to cancel", "enter": True}, headers=auth)
    assert res.status_code == 204
    assert pane.sent == [("text", "why esc to cancel"), ("key", "Enter")]


def test_runtime_without_busy_input_falls_back_to_normal_enter(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    pane, sid = _pane(app, tmux, "opencode", "working...")
    _set_steer(client, auth, True)
    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "hi", "enter": True}, headers=auth)
    assert res.status_code == 204
    assert pane.sent == [("text", "hi"), ("key", "Enter")]


def test_steer_setting_persists_is_hub_only_and_forwards_to_nodes(
    make_app: Callable[..., FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    node = make_app(state_dir=tmp_path / "node")
    hub = make_app(state_dir=tmp_path / "hub")
    _, token = hub.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {token}"}
    client = TestClient(hub)

    # Persisted across restart on the hub.
    _set_steer(client, auth, True)
    assert hub.state.settings.sessions.steer is True
    assert make_app(state_dir=tmp_path / "hub").state.settings.sessions.steer is True

    # Hub-only: omitted from node settings and refused when patched on a node.
    def over_the_link(_name: str, method: str, params: dict[str, Any], _timeout: float = 20) -> Any:
        return node.state.hub.api.handle(method, params)

    monkeypatch.setattr(hub.state.node_sessions, "call", over_the_link)
    on_node = client.get("/v1/settings", params={"node": "laptop"}, headers=auth).json()["settings"]
    assert "sessions.steer" not in {s["key"] for s in on_node}
    refused = client.patch(
        "/v1/settings", params={"node": "laptop"}, json={"values": {"sessions.steer": True}}, headers=auth
    )
    assert refused.status_code == 400 and "set on the hub" in refused.json()["detail"]

    # Forwarding owner_input to a node stamps the hub's `sessions.steer` setting onto `SendInput`.
    forwarded: list[SendInput] = []
    monkeypatch.setattr(hub.state.directory, "_on_node", lambda _sid: True)
    monkeypatch.setattr(
        hub.state.node_sessions,
        "owner_input",
        lambda _sid, body: (forwarded.append(body), False)[1],
    )
    res = client.post("/v1/sessions/laptop~s1/input", json={"text": "steer this", "enter": True}, headers=auth)
    assert res.status_code == 204
    assert len(forwarded) == 1 and forwarded[0].steer is True


def test_background_wait_sessions_submit_with_plain_enter_even_when_steer_is_on(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    """When an agent is waiting at an idle prompt box on background tasks (Antigravity BackgroundWait,
    Claude Code '1 shell, 1 monitor', or Codex '1 background terminal running'), owner messages submit with
    plain Enter rather than active-turn steer/queue shortcuts."""
    _set_steer(client, auth, True)

    # Antigravity: hook.state == BUSY with background=True at an idle prompt box must send Enter, not M-m.
    agy_pane, agy_sid = _pane(app, tmux, "agy", screens.ANTIGRAVITY_BACKGROUND_WAIT)
    app.state.sessions.live_of(agy_sid).hook = HookState(state=AgentState.BUSY, at=time.monotonic(), background=True)
    app.state.monitor.tick()
    assert app.state.directory.get(agy_sid).state == AgentState.BUSY
    agy_pane.sent.clear()
    res = client.post(f"/v1/sessions/{agy_sid}/input", json={"text": "status?", "enter": True}, headers=auth)
    assert res.status_code == 204
    assert agy_pane.sent == [("text", "status?"), ("key", "Enter")]

    # Antigravity subagent wait at an idle prompt box also stays BUSY and submits with plain Enter, not M-m.
    agy_pane.screen = screens.ANTIGRAVITY_SUBAGENT_WAIT
    app.state.monitor.tick()
    assert app.state.directory.get(agy_sid).state == AgentState.BUSY
    agy_pane.sent.clear()
    res = client.post(f"/v1/sessions/{agy_sid}/input", json={"text": "progress?", "enter": True}, headers=auth)
    assert res.status_code == 204
    assert agy_pane.sent == [("text", "progress?"), ("key", "Enter")]

    # Claude Code: idle prompt box with live background tasks ("1 shell, 1 monitor") sends Enter, not C-x C-s.
    cc_bg = (
        "──────────────────────────────────────────────────\n"
        "❯ \n"
        "──────────────────────────────────────────────────\n"
        "  ⏵⏵ auto mode on · 1 shell, 1 monitor · ↓ to manage\n"
    )
    cc_pane, cc_sid = _pane(app, tmux, "claude", cc_bg)
    _set_hook(app, cc_sid, AgentState.IDLE)
    app.state.monitor.tick()
    assert app.state.directory.get(cc_sid).state == AgentState.BUSY
    cc_pane.sent.clear()
    res = client.post(f"/v1/sessions/{cc_sid}/input", json={"text": "eta?", "enter": True}, headers=auth)
    assert res.status_code == 204
    assert cc_pane.sent == [("text", "eta?"), ("key", "Enter")]

    # Codex: idle composer with background terminal running sends Enter even when steer=False (queue=Tab).
    _set_steer(client, auth, False)
    cx_pane, cx_sid = _pane(app, tmux, "codex", "› \n\n  1 background terminal running · /ps to view\n")
    _set_hook(app, cx_sid, AgentState.IDLE)
    app.state.monitor.tick()
    assert app.state.directory.get(cx_sid).state == AgentState.BUSY
    cx_pane.sent.clear()
    res = client.post(f"/v1/sessions/{cx_sid}/input", json={"text": "check logs", "enter": True}, headers=auth)
    assert res.status_code == 204
    assert cx_pane.sent == [("text", "check logs"), ("key", "Enter")]
