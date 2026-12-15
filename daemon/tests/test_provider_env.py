"""A daemon started inside a Claude Code session keeps that session's provider settings from every agent, says how
to start it cleanly, and `muxtower run` won't autostart one there."""

import subprocess
from pathlib import Path

import pytest

from muxtower.cli.client import NOT_INSIDE_CLAUDE, DaemonError, LocalDaemon
from muxtower.cli.serve import INSIDE_CLAUDE_WARNING, inside_claude_code
from muxtower.config import load_settings
from muxtower.infra import tmux
from muxtower.infra.tmux import TmuxCli, drop_provider_env, without_inside_claude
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
    assert set(env) == {"GOOGLE_OAUTH_CLIENT_ID", "HOME"}  # an owner's terminal has those too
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


def test_a_running_server_loses_what_only_it_has(env: dict[str, str]) -> None:
    del env["ANTHROPIC_BASE_URL"], env["CLAUDE_CODE_USE_BEDROCK"]  # this daemon was started cleanly
    server = Server({**GATEWAY, "PATH": "/usr/bin"})
    assert server.tidy_server("muxtower", PATTERNS) == (["ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK"], False)
    assert server.unset == ["ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK"]  # never the daemon's own, nor others
    assert Server({"CLAUDECODE": "1"}).tidy_server("muxtower", PATTERNS) == ([], True)
    assert Server(None).tidy_server("muxtower", PATTERNS) == ([], False)  # no server yet: nothing to do


def test_serve_warns_with_the_way_out(env: dict[str, str], tmp_path: Path) -> None:
    settings = load_settings(env={}, overrides={"state_dir": tmp_path})
    assert inside_claude_code(settings, Server({"HOME": "/home/dev"}), inside=False) is None
    assert inside_claude_code(settings, Server({"CLAUDECODE": "1"}), inside=False) == INSIDE_CLAUDE_WARNING
    del env["ANTHROPIC_BASE_URL"]
    assert inside_claude_code(settings, Server(GATEWAY), inside=False) == INSIDE_CLAUDE_WARNING  # only it has one
    assert "tmux -L muxtower kill-server" in INSIDE_CLAUDE_WARNING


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
