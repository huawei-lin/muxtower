"""The slash commands anyone but the owner may send a session (`agent_slash_commands` of its runtime,
`sessions/shell_prefix.py`): any other at a line's start is refused, as a shell prefix is."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.spec import RuntimeConfig
from muxtower.sessions.shell_prefix import slash_command
from tests.fakes import FakeTmux
from tests.test_runtime_overlay import SHIPPED, load
from tests.test_task_box import team, typed
from tests.test_teams import _tool

ALLOWED = ["compact", "clear"]


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("/model opus", "model"),
        ("/permissions", "permissions"),
        ("looks good\n/login", "login"),
        ("  /my-skill do it", "my-skill"),
        ("ok\x15/config", "config"),  # Ctrl-U empties the box: a prompt of its own
        ("／hooks", "hooks"),  # a full-width "／" (NFKC: "/")
        ("/plugin:run x", "plugin:run"),
        ("/COMPACT\n/Model", "Model"),  # case ignored for what is allowed, not for what is said
    ],
)
def test_a_command_not_listed_is_found(text: str, found: str) -> None:
    assert slash_command(text, ALLOWED) == found


@pytest.mark.parametrize(
    "text",
    ["/compact", "/clear\n/compact keep the plan", "see /srv/x", "/srv/x is ready", "a/b", "//", "/", "and/or /model"],
)
def test_an_allowed_command_a_path_or_prose_is_not(text: str) -> None:
    assert slash_command(text, ALLOWED) is None


def test_a_runtime_that_lists_none_takes_no_command() -> None:
    assert slash_command("/compact", []) == "compact"


def test_the_shipped_runtimes_let_agents_compact_and_nothing_that_changes_settings(app: FastAPI) -> None:
    runtimes = app.state.sessions.runtimes
    risky = {"config", "permissions", "login", "logout", "model", "hooks", "mcp", "plugin", "init", "memory"}
    for name in ("claude-code", "codex", "opencode"):
        allowed = set(runtimes[name].config.agent_slash_commands)
        assert "compact" in allowed and not allowed & risky, name


def test_an_owners_file_adds_commands_and_drops_a_bad_one(tmp_path: Path) -> None:
    shipped = SHIPPED["codex"].config.agent_slash_commands
    runtime = load(tmp_path, "codex", 'name = "codex"\nagent_slash_commands = ["review"]\n')
    assert runtime.config.agent_slash_commands == [*shipped, "review"]
    with pytest.raises(ValueError, match="agent_slash_commands"):
        RuntimeConfig.model_validate({"name": "x", "binary": "x", "agent_slash_commands": ["/model"]})


def test_an_agents_command_outside_the_list_is_refused(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path
) -> None:
    token, worker, pane = team(app, client, tmux, tmp_path)
    refused = _tool(client, token, "send_message", session_id=worker.id, text="/model opus")
    assert refused.startswith(f"ERROR muxtower refuses the slash command /model into worker ({worker.id})"), refused
    assert "/compact" in refused  # it says what is allowed
    tasked = _tool(client, token, "send_task", to=worker.id, text="done\n/permissions")
    assert tasked.startswith("ERROR muxtower refuses the slash command /permissions"), tasked
    assert not _tool(client, token, "send_message", session_id=worker.id, text="/compact").startswith("ERROR")
    assert typed(pane) == ["/compact"]
    started = _tool(client, token, "start_session", runtime="claude", cwd=str(tmp_path), prompt="/init")
    assert started.startswith("ERROR muxtower refuses the slash command /init into a new"), started
