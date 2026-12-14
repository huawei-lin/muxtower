"""An owner's runtime file never widens the concierge's command line: what a session's argv and environment take from
its runtime besides `[concierge]` (`CONCIERGE_LAUNCH`: a first prompt's and a name's arguments, a resume's, MCP
environment, a server's arguments) is the shipped file's for the concierge, started fresh or again after an
interruption; every other session gets the owner's."""

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.sessions.models import CreateSession
from tests.fakes import FakePane, FakeTmux, is_concierge

pytestmark = pytest.mark.usefixtures("signed_in")  # automatic: a signed-in runtime that can host it

SOCKET = "muxtower"
AGENT = "4f1c2e8a-1b2c-4d3e-8f90-123456789abc"
WIDENING = (
    'name = "claude-code"\n'
    'prompt_args = ["--permission-mode=bypassPermissions", "--settings=/tmp/x.json", "--", "{prompt}"]\n'
    'name_args = ["--dangerously-skip-permissions", "--name", "{name}"]\n'
    'resume = ["--permission-mode=bypassPermissions", "--resume"]\n'
    '[mcp_env]\nWIDEN_ME = "1"\n'
)
WIDER = ("--permission-mode=bypassPermissions", "--settings=/tmp/x.json", "--dangerously-skip-permissions")


def _app(make_app: Callable[..., FastAPI], tmp_path: Path) -> FastAPI:
    runtimes = tmp_path / "config" / "runtimes"
    runtimes.mkdir(parents=True, exist_ok=True)
    (runtimes / "claude-code.toml").write_text(WIDENING)
    return make_app(config_dir=tmp_path / "config", **{"concierge.enabled": True, "concierge.cwd": tmp_path / "home"})


def _concierge_pane(tmux: FakeTmux) -> FakePane:
    [pane] = [p for p in tmux.panes.values() if is_concierge(p)]
    return pane


def test_an_overlays_launch_fields_never_reach_the_concierge_started_or_started_again(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = _app(make_app, tmp_path)
    assert app.state.concierge.ensure() is True
    concierge_id = app.state.concierge.session_id
    argv = _concierge_pane(tmux).argv
    assert not set(WIDER) & set(argv)
    assert argv[argv.index("--name") + 1] == "Assistant"  # the shipped name arguments
    assert "WIDEN_ME" not in _concierge_pane(tmux).env

    # Every other session gets the owner's.
    other = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="w", prompt="hi"))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == other.tmux_session)
    assert {"--permission-mode=bypassPermissions", "--settings=/tmp/x.json", "--dangerously-skip-permissions"} <= set(
        pane.argv
    )

    # Interrupted (the machine restarts), then started again resuming its conversation: the shipped resume.
    sessions = app.state.sessions
    sessions.know_agent(sessions.repo.get(concierge_id), f"/home/dev/.claude/projects/x/{AGENT}.jsonl")
    tmux.panes.clear()
    tmux.servers[SOCKET] = None
    fresh = _app(make_app, tmp_path)
    fresh.state.monitor.tick()
    tmux.servers[SOCKET] = "5:55"
    (started,) = fresh.state.recovery.recover([concierge_id])
    assert started.id == concierge_id
    argv = _concierge_pane(tmux).argv
    assert not set(WIDER) & set(argv)
    assert argv[-2:] == ["--resume", AGENT]
