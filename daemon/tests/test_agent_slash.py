"""The slash commands anyone but the owner may send a session (`agent_slash_commands` of its runtime,
`sessions/shell_prefix.py`): text that starts with any other is refused (`slash/syntax.py`: after whitespace, line
breaks and format characters too). Where its runtime takes a pasted message of several lines as one prompt
(`paste_is_one_prompt`), only the start counts, unless the text holds a control character that could start a prompt
of its own; elsewhere every line's start."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict
from muxtower.mcp.sender import headed
from muxtower.runtimes.spec import RuntimeConfig, load_runtimes
from muxtower.sessions.shell_prefix import SlashRule, refuse_slash, runtime_slash_rule, slash_command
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
        ("\ufeff/login", "login"),  # a byte-order mark (which JavaScript's trim() takes off) counts as nothing
        ("\u200b\u200c\u200d\u2060 /login", "login"),  # nor do zero-width spaces, joiners, word joiners
        ("／hooks", "hooks"),  # a full-width "／" (NFKC: "/")
        ("/plugin:run x", "plugin:run"),
        ("/Model\nkeep the plan", "Model"),  # case ignored for what is allowed, not for what is said
        ("/**\n * a comment", "**"),  # at the start, even "/**" is a word: refused, not guessed at
        # A control character can start a prompt past the start: then every line counts, as before.
        ("ok\x15/config", "config"),  # Ctrl-U empties the box
        ("ok\r/login", "login"),  # typed, a lone carriage return sends "ok"
        ("done\x1b[201~\nthen\n/login", "login"),  # an Escape ends the paste: each line is an Enter
        ("/COMPACT\x1b\n/model", "model"),
        ("\x1b[200~/model opus", "model"),  # its marker is taken out as it is typed (`terminal/as_sent.py`)
    ],
)
def test_text_that_starts_with_a_command_not_listed_is_found(text: str, found: str) -> None:
    assert slash_command(text, ALLOWED, one_prompt=True) == found
    assert slash_command(text, ALLOWED) == found  # every line's start includes the first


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
    assert slash_command(text, ALLOWED, one_prompt=True) is None


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("looks good\n/login", "login"),
        ("the new header:\n/**\n * Retries a request.\n */", "**"),  # a C comment as pasted, no diff's "+"
        ("see below\n\n/model opus", "model"),
        ("ok\r\n\ufeff/login", "login"),
        ("ok\n\x1b[201~/login", "login"),  # its marker is taken out as it is typed
    ],
)
def test_where_a_paste_may_not_be_one_prompt_every_line_counts(text: str, found: str) -> None:
    """A runtime that does not say `paste_is_one_prompt` may take each line as a prompt of its own."""
    assert slash_command(text, ALLOWED) == found
    assert slash_command(text, ALLOWED, one_prompt=True) is None


def test_the_runtime_says_whether_its_paste_is_one_prompt(tmp_path: Path) -> None:
    shipped = load_runtimes(None)
    assert all(shipped[n].config.paste_is_one_prompt for n in ("claude-code", "codex", "opencode", "antigravity"))
    refuse_slash("looks good\n/login", shipped["claude-code"], "x")
    refuse_slash("looks good\n/login", shipped["antigravity"], "x")
    rule = runtime_slash_rule(shipped["claude-code"])
    assert rule.one_prompt and "compact" in rule.allowed
    assert runtime_slash_rule(None) == SlashRule([], False)  # not known here: nothing allowed, every line
    with pytest.raises(Conflict, match="/login"):
        refuse_slash("/login", shipped["antigravity"], "x")
    with pytest.raises(Conflict, match="/login"):
        refuse_slash("looks good\n/login", None, "x")  # a runtime not known here: every line
    owners = load(tmp_path, "claude-code", 'name = "claude-code"\npaste_is_one_prompt = false\n')
    with pytest.raises(Conflict, match="/login"):
        refuse_slash("looks good\n/login", owners, "x")


def test_one_rule_says_what_a_slash_command_is() -> None:
    """The guard, send_message's head and the owner's memory ask the same question the same way."""
    me = "x (a device, not a session)"
    for text in ("/compact", "  /compact", "\n/compact", "\ufeff/compact keep it"):
        assert command_word(text) == command_word(text, compat=False) == "compact"
        assert headed(text, me, False, []) == text  # a command goes without a head: one would make it prose
    # A command over several lines is headed (its command prose, never run); so is a later line, a path.
    for text in ("/compact\nkeep the plan", "/compact\rkeep", "looks good\n/compact", DIFF, "/srv/x"):
        assert headed(text, me, False, []).startswith("[muxtower message from")
    assert command_word("/compact\nkeep the plan") == "compact"
    assert command_word("looks good\n/compact") is None and command_word(DIFF) is None
    assert command_word("／compact") == "compact" and command_word("／compact", compat=False) is None


def test_a_runtime_that_lists_none_takes_no_command() -> None:
    assert slash_command("/compact", []) == "compact"


def test_the_shipped_runtimes_let_agents_compact_and_nothing_that_changes_settings(app: FastAPI) -> None:
    runtimes = app.state.sessions.runtimes
    risky = {"config", "permissions", "login", "logout", "model", "hooks", "mcp", "plugin", "init", "memory"}
    for name in ("claude-code", "codex", "opencode", "antigravity"):
        allowed = set(runtimes[name].config.agent_slash_commands)
        assert "compact" in allowed and not allowed & risky, name
    # Antigravity's /context and /usage open a panel that stays until Escape.
    assert set(runtimes["antigravity"].config.agent_slash_commands) == {"clear", "compact", "new"}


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
