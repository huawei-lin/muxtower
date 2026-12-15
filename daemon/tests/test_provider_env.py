"""A daemon started inside a Claude Code session keeps that session's provider settings from every agent, says how
to start it cleanly, and `muxtower run` won't autostart one there."""

import subprocess
from pathlib import Path

import pytest

from muxtower.cli.client import NOT_INSIDE_CLAUDE, DaemonError, LocalDaemon
from muxtower.cli.serve import HELD_WARNING, INSIDE_CLAUDE_WARNING, inside_claude_code
from muxtower.config import load_settings
from muxtower.infra import tmux
from muxtower.infra.tmux import (
    STARTED_INSIDE_MARK,
    Tidied,
    TmuxCli,
    drop_provider_env,
    started_inside_claude,
    without_inside_claude,
)
from muxtower.runtimes.spec import load_runtimes

PATTERNS = load_runtimes(None)["claude-code"].config.inherited_provider_env
GATEWAY = {
    "ANTHROPIC_BASE_URL": "https://gateway.example",
    "ANTHROPIC_DEFAULT_SONNET_MODEL": "made-up-model",
    "CLAUDE_CODE_USE_BEDROCK": "1",
    "CLAUDE_CODE_OAUTH_SCOPES": "made:up",
    "GOOGLE_OAUTH_CLIENT_ID": "made-up-client",
    "HOME": "/home/dev",
}


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """The tmux env, as this daemon would give it, made up; and nothing dropped yet."""
    fake = dict(GATEWAY)
    monkeypatch.setattr(tmux, "_ENV", fake)
    monkeypatch.setattr(tmux, "_DROPPED", ())
    return fake


def test_inside_claude_code_its_provider_settings_reach_no_agent(env: dict[str, str]) -> None:
    dropped = drop_provider_env(PATTERNS, inside=True)
    assert dropped == [
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_DEFAULT_SONNET_MODEL",
        "CLAUDE_CODE_OAUTH_SCOPES",
        "CLAUDE_CODE_USE_BEDROCK",
    ]
    assert set(env) == {"GOOGLE_OAUTH_CLIENT_ID", "HOME", STARTED_INSIDE_MARK}  # an owner's terminal has those too
    launched = without_inside_claude(["claude"], {*GATEWAY, "CLAUDECODE"}, given={"ANTHROPIC_BASE_URL"})
    unset = {launched[i + 1] for i, arg in enumerate(launched) if arg == "-u"}
    # Unset in the agent's pane, but for what its launch sets on purpose (a binding's gateway).
    assert unset == {
        "ANTHROPIC_DEFAULT_SONNET_MODEL",
        "CLAUDE_CODE_OAUTH_SCOPES",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDECODE",
    }


def test_otherwise_the_owners_own_settings_are_never_touched(env: dict[str, str]) -> None:
    assert drop_provider_env(PATTERNS, inside=False) == []
    assert env == GATEWAY  # a company's Bedrock in the owner's shell keeps working
    assert without_inside_claude(["claude"], set(GATEWAY)) == ["claude"]


class Server(TmuxCli):
    """A tmux server already running, with `shown` as its global environment; records what is unset."""

    def __init__(self, shown: dict[str, str] | None) -> None:
        super().__init__()
        self.shown, self.unset = shown, list[str]()

    def server_id(self, socket: str) -> str | None:
        return None if self.shown is None else "1:1"

    def _run(self, socket: str, *args: str, **_: object) -> subprocess.CompletedProcess[str]:
        if args[:2] == ("set-environment", "-gu"):
            self.unset.append(args[2])
        out = "\n".join(f"{k}={v}" for k, v in (self.shown or {}).items()) + "\n-REMOVED\n"
        return subprocess.CompletedProcess(args, 0, out, "")


def test_a_running_server_is_tidied_only_when_it_came_from_claude_code(env: dict[str, str]) -> None:
    del env["ANTHROPIC_BASE_URL"], env["CLAUDE_CODE_USE_BEDROCK"]  # this daemon was started cleanly
    # First started from a terminal with the owner's Bedrock, the daemon now from a service without it: kept.
    owners = Server({**GATEWAY, "PATH": "/usr/bin"})
    assert owners.tidy_server("muxtower", PATTERNS, inside=False) == Tidied(
        [], ["ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK"], False
    )
    assert owners.unset == []
    # Started by a daemon inside Claude Code (its mark), or inside one itself: unset, never the daemon's own.
    for came_from in ({STARTED_INSIDE_MARK: "1"}, {"CLAUDECODE": "1"}):
        marked = Server({**GATEWAY, **came_from})
        assert marked.tidy_server("muxtower", PATTERNS, inside=False) == Tidied(
            ["ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK"], [], True
        )
        assert marked.unset == ["ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK"]
    assert Server(GATEWAY).tidy_server("muxtower", PATTERNS, inside=True).unset == [
        "ANTHROPIC_BASE_URL",
        "CLAUDE_CODE_USE_BEDROCK",
    ]  # this daemon inside one now: whatever the server has of it goes
    assert Server(None).tidy_server("muxtower", PATTERNS, inside=True) == Tidied([], [], False)  # no server yet


def test_a_server_this_daemon_starts_inside_claude_code_is_marked(env: dict[str, str]) -> None:
    drop_provider_env(PATTERNS, inside=True)
    assert env[STARTED_INSIDE_MARK] == "1"  # in the server's environment, so a later clean daemon can tidy it
    launched = without_inside_claude(["claude"], {STARTED_INSIDE_MARK, "HOME"})
    assert launched == ["env", "-u", STARTED_INSIDE_MARK, "claude"]  # never in a pane


@pytest.mark.parametrize(
    ("given", "inside"),
    [
        ({"CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "cli"}, True),
        ({"CLAUDE_CODE_ENTRYPOINT": "sdk-ts"}, True),
        ({"CLAUDE_CODE_SSE_PORT": "4242", "ENABLE_IDE_INTEGRATION": "true"}, False),  # an editor's terminal
        ({"CLAUDE_PID": "4242"}, False),  # a stray one
        ({"CLAUDECODE": "0"}, False),
    ],
)
def test_inside_is_only_a_claude_code_sessions_own_env(given: dict[str, str], inside: bool) -> None:
    assert started_inside_claude({"HOME": "/home/dev", **given}) is inside


def test_serve_warns_with_the_way_out(env: dict[str, str], tmp_path: Path) -> None:
    settings = load_settings(env={}, overrides={"state_dir": tmp_path})
    assert inside_claude_code(settings, Server({"HOME": "/home/dev"}), inside=False) is None
    assert inside_claude_code(settings, Server({"CLAUDECODE": "1"}), inside=False) == INSIDE_CLAUDE_WARNING
    assert "tmux -L muxtower kill-server" in INSIDE_CLAUDE_WARNING
    del env["ANTHROPIC_BASE_URL"]
    held = Server(GATEWAY)  # only the server has it, and nothing says where from: named, not blamed, kept
    told = inside_claude_code(settings, held, inside=False)
    assert told == HELD_WARNING.format(names="ANTHROPIC_BASE_URL") and held.unset == []
    assert "Claude Code" not in told and "tmux -L muxtower kill-server" in told
    assert inside_claude_code(settings, Server(None), inside=True) == INSIDE_CLAUDE_WARNING  # this daemon


def test_run_never_autostarts_a_daemon_inside_claude_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    daemon = LocalDaemon(load_settings(env={}, overrides={"state_dir": tmp_path}))
    started = list[object]()
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: started.append(a))
    monkeypatch.setattr(daemon, "running", lambda: False)
    with pytest.raises(DaemonError, match="normal terminal") as refused:
        daemon.ensure_running(inside=True)
    assert str(refused.value) == NOT_INSIDE_CLAUDE and started == []
    monkeypatch.setattr(daemon, "running", lambda: True)
    daemon.ensure_running(inside=True)  # one already running answers as before
