"""A first prompt reaches the agent as it was written, whatever its length, lines or characters: last, after
`--` (Claude Code's `--mcp-config` takes several values, and took the prompt for one more, exiting at once).
An agent that exits as it starts is no session: starting it fails with what it said, here and on a node."""

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict
from muxtower.infra.tmux import literal
from muxtower.mcp.session_tools import StartArgs
from muxtower.sessions.models import CreateSession
from muxtower.teams.heads import read_head
from tests.fakes import FakeTmux

PROMPT = (
    "Set up the phone check 📱✅🤝🔒 — “quoted” 'single' \"double\" https://example.com/a?b=c&d=e\n"
    "• 中文的一行，带「引号」\n"
) * 30 + "and end with a semicolon;"


def _argv(tmux: FakeTmux, session_id: str) -> list[str]:
    return next(p for p in tmux.panes.values() if p.env.get("MUXTOWER_SESSION_ID") == session_id).argv


def test_the_first_prompt_is_the_last_argument_after_every_option(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    tools = app.state.mcp.session_tools
    said = tools.start_session(StartArgs(cwd=str(tmp_path), prompt=PROMPT))
    created = next(s for s in app.state.directory.list() if s.id in said)
    argv = _argv(tmux, created.id)
    assert any(a.startswith("--mcp-config=") for a in argv) and argv[-2] == "--"
    # Whole, after the head that says which caller started it (an agent's words, not the owner's).
    head = read_head(argv[-1])
    assert head is not None and argv[-1][head.body_at :] == PROMPT
    assert len(PROMPT.encode()) > 3000


def test_a_prompt_ending_in_a_semicolon_keeps_it_through_tmux() -> None:
    assert literal("end;") == "end\;" and literal(";") == "\;" and literal("mid;dle") == "mid;dle"
    assert literal("end\;") == "end\\\;"  # tmux takes the last "\;" for ";": the backslash before stays


def test_an_agent_that_exits_as_it_starts_is_an_error_with_what_it_said(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    client = TestClient(app)
    _, token = app.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {token}"}
    tmux.exits_with = "Error: Invalid MCP configuration"
    refused = client.post("/v1/sessions", json={"runtime": "claude", "cwd": str(tmp_path)}, headers=auth)
    assert refused.status_code == 409 and "Invalid MCP configuration" in refused.json()["detail"]
    assert client.get("/v1/sessions", headers=auth).json() == []  # no session left behind
    tmux.exits_with = "Error: no such thing"
    with pytest.raises(Conflict, match="no such thing"):
        app.state.mcp.session_tools.start_session(StartArgs(cwd=str(tmp_path), prompt=PROMPT))  # not "Started"


def test_on_a_node_the_same(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> None:
    node = make_app(state_dir=tmp_path / "node")
    request = {"runtime": "claude", "cwd": str(tmp_path), "prompt": PROMPT}
    made = node.state.hub.api.handle("create", {"request": request})  # as the hub forwards it
    assert _argv(tmux, made["id"])[-2:] == ["--", PROMPT]
    tmux.exits_with = "Error: Invalid MCP configuration"
    with pytest.raises(Conflict, match="Invalid MCP configuration"):
        node.state.hub.api.handle("create", {"request": request})


def test_the_hub_forwards_the_prompt_to_the_node() -> None:
    from muxtower.sessions.models import CreateSession

    body = CreateSession(runtime="claude", cwd="/w", prompt=PROMPT, node="mac").model_copy(update={"node": None})
    assert body.model_dump(mode="json")["prompt"] == PROMPT  # what `NodeSource.create` sends


def test_nothing_follows_the_prompt_args_of_any_shipped_runtime(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    """Its first prompt is the last thing on its command line, as its `prompt_args` say it, with its harness,
    hooks, MCP and a resume in front: an argument after `--` would be read as the prompt, or lost."""
    from muxtower.runtimes.spec import load_runtimes

    resumed = "0f0e0d0c-0000-4000-8000-00000000abcd"
    app = make_app()
    app.state.sessions.account_readers = None  # whether its transcript is there is not this test's
    for name, runtime in load_runtimes(None).items():
        prompt = "Plan the launch -- --fast"
        asked = CreateSession(runtime=name, cwd=str(tmp_path), prompt=prompt, resume=resumed)
        session = app.state.sessions.create(asked)
        argv = next(p for p in tmux.panes.values() if p.info.session_name == session.tmux_session).argv
        given = [arg.replace("{prompt}", prompt) for arg in runtime.config.prompt_args]
        assert given, f"{name} says how it takes a prompt"
        assert argv[-len(given) :] == given, (name, argv)
        assert resumed in argv[: -len(given)] and len(argv) > len(given) + 2, (name, argv)  # resume, hooks in front
