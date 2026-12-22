"""The default launch follows the CLI. Explicit selections use the native flag."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Forbidden
from muxtower.runtimes.models import APPROVABLE_STATES
from muxtower.runtimes.spec import builtin_spec, load_runtimes
from muxtower.sessions.launch import agent_may_ask
from tests.fakes import FakeTmux


@pytest.mark.parametrize(
    ("mode", "flags"),
    [
        (None, []),
        ("plan", ["--mode", "plan"]),
        ("accept-edits", ["--mode", "accept-edits"]),
        ("auto", ["--mode", "auto"]),
        ("bypass", ["--dangerously-skip-permissions"]),
    ],
)
def test_native_modes(
    mode: str | None,
    flags: list[str],
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
) -> None:
    request = {"runtime": "antigravity", "permission_mode": mode, "cwd": str(tmp_path), "prompt": "Draft a list"}
    result = client.post("/v1/sessions", json=request, headers=auth)
    assert result.status_code in (200, 201)
    session = result.json()
    pane = tmux.pane(app.state.sessions.record(session["id"]).pane)
    assert pane.argv == ["agy", *flags, "--prompt-interactive=Draft a list"]
    assert session["permission_mode"] == mode
    assert not pane.sent


def test_no_implicit_escalation(client: TestClient, auth: dict[str, str]) -> None:
    from muxtower.runtimes.models import AgentState

    spec = builtin_spec("antigravity")
    assert not spec.trigger_start_mode
    assert spec.auto_approve_states == [AgentState.NEEDS_PERMISSION]
    choices = client.get("/v1/runtimes", headers=auth).json()
    info = next(item for item in choices if item["name"] == spec.name)
    assert info["default_mode"] == "agent"
    assert [m["id"] for m in info["permission_modes"]] == ["plan", "accept-edits", "auto", "bypass"]
    assert not info["permission_modes"][2]["dangerous"]
    assert info["permission_modes"][-1]["dangerous"]
    for mode in ("bypass", "auto", "accept-edits"):
        with pytest.raises(Forbidden):
            agent_may_ask(spec, mode, "agent", False)


@pytest.mark.parametrize("fragment", ["Approve plan", "Allow all network access?", "Yes, allow access"])
def test_partial_permission_text_has_no_actions(fragment: str) -> None:
    runtime = load_runtimes(None)["antigravity"]
    for text in (fragment, f"{fragment}\n> 1. Yes\n  2. No", f"> {fragment}\n─────────\n? for shortcuts"):
        found = runtime.classify(text)
        assert found.state not in APPROVABLE_STATES
        assert found.menu is None and runtime.parse_menu(text) is None
