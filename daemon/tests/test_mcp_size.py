"""What muxtower's MCP adds to every agent's context: the tools/list it lists (an ordinary session's and the
concierge's) and the instructions, in characters. Kept under a budget, so a description that grows shows up
here. `pytest -s tests/test_mcp_size.py` prints the numbers. Made-up data only."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.fakes import FakeTmux
from tests.test_inbox_mcp import _hub, _rpc

pytestmark = pytest.mark.usefixtures("signed_in")  # the concierge on its automatic runtime: one signed in

# Characters of the tools as listed (JSON, compact), and of the instructions. The triggers an agent keeps
# (create_trigger, list_triggers, change_trigger: 1227 chars, and two lines of instructions: 184) raised them
# by just that, from 10000, 16500 and 2300; create_trigger's `to` taken out (92 chars, with its line on
# send_task in) lowered the tools' by that. approve's and deny's `expected` (the request the agent read, so
# an answer never lands on the next one) raised both by 227. start_session's `note` (roles are short labels,
# what a session does goes in its note) raised everyone's by 53 and the instructions' by 24. `versions` (muxtower's
# version on each machine, so an agent checks it with its own token, not the CLI's) raised both by 149. "send a
# slash command (only those its runtime lets agents send; others are the owner's)" raised the instructions' by 66.
# fresh_start adds 476 characters for ordinary sessions and one instruction line (66).
# Sub-agent archive reminders (start_session +74, unwatch_session +86, instructions +259) raised the budgets by that.
# start_session's `model` and `effort` add 53 characters to ordinary tools and start_session.
# fork_session adds 925 characters for both ordinary sessions and the concierge, plus one instruction line (130).
# add_todo adds 281 characters to ordinary sessions.
EVERYONES_BUDGET = 13469
CONCIERGES_BUDGET = 19078
INSTRUCTIONS_BUDGET = 3040
START_SESSION_BUDGET = 1883


def _size(tools: list[dict[str, object]]) -> int:
    return sum(len(json.dumps(t, ensure_ascii=False, separators=(",", ":"))) for t in tools)


def test_what_every_agent_is_given_stays_small(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    app, concierge, worker, _ = _hub(make_app, tmp_path, tmux)
    client = TestClient(app)
    everyones = _rpc(client, worker, "tools/list").json()["result"]["tools"]
    concierges = _rpc(client, concierge, "tools/list").json()["result"]["tools"]
    instructions = _rpc(client, worker, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
    start = next(t for t in everyones if t["name"] == "start_session")
    assert "fresh_start" not in {t["name"] for t in concierges}
    sizes = {
        "tools (an ordinary session)": (len(everyones), _size(everyones)),
        "tools (the concierge)": (len(concierges), _size(concierges)),
        "instructions": (1, len(instructions["instructions"])),
        "start_session": (1, _size([start])),
    }
    for what, (count, chars) in sizes.items():
        print(f"{what}: {count} tool(s), {chars} chars")
    for t in sorted(everyones, key=lambda t: -_size([t]))[:6]:
        print(f"  {t['name']}: {_size([t])}")
    assert sizes["tools (an ordinary session)"][1] <= EVERYONES_BUDGET
    assert sizes["tools (the concierge)"][1] <= CONCIERGES_BUDGET
    assert sizes["instructions"][1] <= INSTRUCTIONS_BUDGET
    assert sizes["start_session"][1] <= START_SESSION_BUDGET
