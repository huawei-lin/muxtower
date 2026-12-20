"""The slash commands anyone but the owner may send a session (`agent_slash_commands` of its runtime,
`sessions/shell_prefix.py`): text that starts with any other is refused. Only its start counts (`slash/syntax.py`),
after whitespace, line breaks too; a later line that starts with "/" is prose, unless the text holds a control
character that could start a prompt of its own."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.mcp.sender import headed
from muxtower.runtimes.spec import RuntimeConfig
from muxtower.sessions.shell_prefix import slash_command
from muxtower.slash.syntax import command_word
from tests.fakes import FakeTmux
from tests.test_runtime_overlay import SHIPPED, load
from tests.test_task_box import team, typed
from tests.test_teams import _tool

ALLOWED = ["compact", "clear"]
# A pasted diff: a C comment's "/**" opens a line, and a path stands on its own.
DIFF = """Here is the change:
@@ -1,3 +1,6 @@
+/**
+ * Retries a request.
+ */
 int retry(void);
/srv/build/out.log
"""


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("/model opus", "model"),
        ("/permissions", "permissions"),
        ("  /my-skill do it", "my-skill"),  # leading whitespace counts as nothing
        ("\n\t /config", "config"),  # nor do leading line breaks
        ("\u3000/login", "login"),  # an ideographic space is whitespace too
        ("／hooks", "hooks"),  # a full-width "／" (NFKC: "/")
        ("/plugin:run x", "plugin:run"),
        ("/Model\nkeep the plan", "Model"),  # case ignored for what is allowed, not for what is said
        ("/**\n * a comment", "**"),  # at the start, even "/**" is a word: refused, not guessed at
        # A control character can start a prompt past the start: then every line counts, as before.
        ("ok\x15/config", "config"),  # Ctrl-U empties the box
        ("ok\r/login", "login"),  # typed, a lone carriage return sends "ok"
        ("done\x1b[201~\nthen\n/login", "login"),  # an Escape ends the paste: each line is an Enter
        ("/COMPACT\x1b\n/model", "model"),
    ],
)
def test_text_that_starts_with_a_command_not_listed_is_found(text: str, found: str) -> None:
    assert slash_command(text, ALLOWED) == found


@pytest.mark.parametrize(
    "text",
    [
        "/compact",
        "  /clear",
        "/clear\n/compact keep the plan",
        "looks good\n/login",  # a later line is prose
        "see below\n\n/model opus\n/permissions",
        DIFF,
        DIFF.replace("\n", "\r\n"),  # CRLF line breaks are line breaks, not carriage returns
        "tabs\tare\twhitespace\n/model",
        "see /srv/x",
        "/srv/x is ready",
        "a/b",
        "//",
        "/",
        "and/or /model",
    ],
)
def test_an_allowed_command_a_later_line_a_path_or_prose_is_not(text: str) -> None:
    assert slash_command(text, ALLOWED) is None


def test_one_rule_says_what_a_slash_command_is() -> None:
    """The guard, send_message's head and the owner's memory ask the same question the same way."""
    me = "x (a device, not a session)"
    for text in ("/compact", "  /compact", "\n/compact", "/compact\nkeep the plan"):
        assert command_word(text) == "compact"
        assert headed(text, me, False, []) == text  # a command goes without a head: one would make it prose
    for text in ("looks good\n/compact", DIFF, "/srv/x"):
        assert command_word(text) is None
        assert headed(text, me, False, []).startswith("[muxtower message from")
    assert command_word("／compact") == "compact" and command_word("／compact", compat=False) is None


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
    for text in ("  /model opus", "\n/model opus", "ok\x15/model"):
        said = _tool(client, token, "send_message", session_id=worker.id, text=text)
        assert said.startswith("ERROR muxtower refuses the slash command /model"), (text, said)
    assert not _tool(client, token, "send_message", session_id=worker.id, text="/compact").startswith("ERROR")
    assert typed(pane) == ["/compact"]
    # An agent's first prompt opens with its head, as a task does: "/init" in it is prose, never run.
    started = _tool(client, token, "start_session", runtime="claude", cwd=str(tmp_path), prompt="/init")
    assert not started.startswith("ERROR"), started


def test_a_later_line_that_starts_with_a_slash_goes_in(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path
) -> None:
    """A teammate's text with a line starting with "/" further down: a diff, a path, a command it only names."""
    token, worker, pane = team(app, client, tmux, tmp_path)
    said = _tool(client, token, "send_message", session_id=worker.id, text=DIFF)
    assert not said.startswith("ERROR"), said
    assert typed(pane)[-1].endswith(DIFF)  # headed, the diff whole
    tasked = _tool(client, token, "send_task", to=worker.id, text="done\n/permissions is the owner's")
    assert not tasked.startswith("ERROR"), tasked
    # A task opens with its head, so even one that starts with a command goes in as prose, never run.
    tasked = _tool(client, token, "send_task", to=worker.id, text="/model opus")
    assert not tasked.startswith("ERROR"), tasked
    started = _tool(client, token, "start_session", runtime="claude", cwd=str(tmp_path), prompt="Review:\n" + DIFF)
    assert not started.startswith("ERROR"), started
