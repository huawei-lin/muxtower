"""A trust prompt is the owner's to answer: an agent's MCP approve and send_message are refused while one
shows, as last read or as the screen reads now (any runtime's `needs_trust` rule). Other prompts are theirs to
answer as before. Made-up data."""

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import RuleConfig, Step
from tests import screens
from tests.fakes import FakeTmux
from tests.test_codex_trust import codex_trust
from tests.test_inbox_mcp import _rpc
from tests.test_trust_dialog import trust_screen

TRUST = {"claude": trust_screen(120), "codex": codex_trust(120)}
ASKS = {"claude": screens.PERMISSION, "codex": screens.CODEX_PERMISSIONS}


def call(client: TestClient, token: str, name: str, **arguments: Any) -> dict[str, Any]:
    return _rpc(client, token, "tools/call", {"name": name, "arguments": arguments}).json()["result"]  # type: ignore[no-any-return]


@pytest.mark.parametrize("command", TRUST)
@pytest.mark.parametrize("read_now", [False, True])
def test_an_agent_can_neither_approve_nor_type_into_a_trust_prompt(
    app: FastAPI, client: TestClient, tmux: FakeTmux, command: str, read_now: bool
) -> None:
    _, token = app.state.tokens.create("phone")
    pane = tmux.add_pane("default", "work", command)
    pane.screen = ASKS[command] if read_now else TRUST[command]
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    if read_now:  # it came up since the last look: its screen says so
        assert session.state == AgentState.NEEDS_PERMISSION
        pane.screen = TRUST[command]
    for tool, arguments in (("approve", {}), ("send_message", {"text": "yes"})):
        refused = call(client, token, tool, session_id=session.id, **arguments)
        assert refused["isError"] and "the owner's to answer" in refused["content"][0]["text"], refused
    assert pane.sent == []


@pytest.mark.parametrize("command", TRUST)
def test_other_prompts_are_still_theirs_to_answer(
    app: FastAPI, client: TestClient, tmux: FakeTmux, command: str
) -> None:
    _, token = app.state.tokens.create("phone")
    pane = tmux.add_pane("default", "work", command)
    pane.screen = ASKS[command]
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    assert not call(client, token, "approve", session_id=session.id)["isError"]
    assert pane.sent
    pane.sent.clear()
    assert not call(client, token, "send_message", session_id=session.id, text="use the staging bucket")["isError"]
    assert pane.sent


def test_deny_and_hold_input_are_for_dialogs_only() -> None:
    with pytest.raises(ValidationError):
        RuleConfig(name="quits", state=AgentState.IDLE, pattern="x", deny=[Step(key="C-c")])
    with pytest.raises(ValidationError):
        RuleConfig(name="holds", state=AgentState.BUSY, pattern="x", hold_input=True)
    RuleConfig(name="trust", state=AgentState.NEEDS_TRUST, pattern="x", deny=[Step(key="C-c")], hold_input=True)
