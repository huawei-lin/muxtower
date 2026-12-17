"""No secret of a session's is ever in an argv. `tmux new-session -e KEY=VALUE` is one, readable in
/proc/*/cmdline by anyone on the machine: the hook token, the MCP token and every `mcp_env` value (which can
carry the owner's own config) go into a 0600 launch file instead, which a small wrapper reads, removes, and
exports before it execs the agent. Launch files a wrapper never read are swept."""

import json
import os
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.hooks.claude_code import ClaudeCodeHooks
from muxtower.hooks.codex import CodexHooks
from muxtower.hooks.ports import HookLaunch, session_token
from muxtower.infra import secret_env
from muxtower.sessions.launch_files import LAUNCH_FILE_MAX_AGE, LaunchFiles
from muxtower.sessions.models import CreateSession
from muxtower.terminal.ports import PaneRef
from tests.fakes import FakePane, FakeTmux

SECRETS = ("MUXTOWER_HOOK_TOKEN", "MUXTOWER_MCP_TOKEN")


def _start(app: FastAPI, tmux: FakeTmux, tmp_path: Path, runtime: str) -> FakePane:
    made = app.state.sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path), name="Plan the launch"))
    return next(p for p in tmux.panes.values() if p.info.session_name == made.tmux_session)


def _argv_text(pane: FakePane) -> str:
    """Everything that is an argv: the agent's own, the wrapper's, and tmux's `-e KEY=VALUE` pairs."""
    return " ".join([*pane.argv, *pane.command, *(f"{k}={v}" for k, v in pane.tmux_env.items())])


@pytest.mark.parametrize("runtime", ["claude", "codex", "opencode"])
def test_no_secret_is_in_any_argv(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, runtime: str
) -> None:
    theirs = {"provider": {"acme": {"options": {"apiKey": "sk-theirs"}}}}
    tmux.inherited_env["OPENCODE_CONFIG_CONTENT"] = json.dumps(theirs)
    pane = _start(make_app(), tmux, tmp_path, runtime)
    secrets = {name: pane.env[name] for name in SECRETS if name in pane.env}
    assert secrets.get("MUXTOWER_HOOK_TOKEN")  # the agent has them ...
    for value in secrets.values():
        assert value not in _argv_text(pane)  # ... and no argv does
    assert "sk-theirs" not in _argv_text(pane)  # an owner's config merged into an mcp_env value neither
    if runtime == "opencode":
        assert "sk-theirs" in pane.env["OPENCODE_CONFIG_CONTENT"] and "OPENCODE_CONFIG_CONTENT" not in pane.tmux_env
    assert pane.tmux_env["MUXTOWER_SESSION_ID"]  # what marks the pane as muxtower's stays on tmux


def test_the_launch_file_is_0600_in_a_0700_folder_and_gone_once_read(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    pane = _start(app, tmux, tmp_path, "claude")
    assert pane.launch_file_mode == 0o600
    folder = app.state.sessions.launch_files.folder
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert list(folder.iterdir()) == []  # the wrapper took it


def test_a_launch_that_fails_before_the_wrapper_ran_leaves_no_file(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    tmux.wrapper_runs = False  # the pane died before its command ran
    tmux.exits_with = "no such file"
    with pytest.raises(Exception, match="exited as it started"):
        _start(app, tmux, tmp_path, "claude")
    assert list(app.state.sessions.launch_files.folder.iterdir()) == []


def test_a_lost_session_is_restored_with_the_token_its_process_holds(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    pane = _start(app, tmux, tmp_path, "claude")
    session_id = pane.tmux_env["MUXTOWER_SESSION_ID"]
    app.state.monitor.tick()
    app.state.sessions.forget(session_id)
    fresh = make_app()
    fresh.state.monitor.tick()
    assert fresh.state.sessions.holds_token(session_id, pane.env["MUXTOWER_HOOK_TOKEN"])


def test_a_pane_an_older_muxtower_started_restores_from_its_tmux_environment(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    """Mixed versions: before this, the token was in the tmux session's environment, where it still is."""
    app = make_app()
    pane = _start(app, tmux, tmp_path, "claude")
    session_id = pane.tmux_env["MUXTOWER_SESSION_ID"]
    pane.tmux_env["MUXTOWER_HOOK_TOKEN"] = pane.env["MUXTOWER_HOOK_TOKEN"]
    pane.process_env_readable = False  # e.g. no /proc
    app.state.monitor.tick()
    app.state.sessions.forget(session_id)
    fresh = make_app()
    fresh.state.monitor.tick()
    assert fresh.state.sessions.holds_token(session_id, pane.env["MUXTOWER_HOOK_TOKEN"])


def test_only_the_named_variables_are_read_from_a_process(tmux: FakeTmux) -> None:
    pane = tmux.add_pane("muxtower", "mxt-0a1b2c3d", "claude")
    pane.env = {"MUXTOWER_HOOK_TOKEN": "t", "AWS_SECRET_ACCESS_KEY": "theirs"}
    assert tmux.agent_env(PaneRef("muxtower", pane.info.pane_id), ("MUXTOWER_HOOK_TOKEN",)) == {
        "MUXTOWER_HOOK_TOKEN": "t"
    }


def test_stale_launch_files_are_swept(tmp_path: Path) -> None:
    files = LaunchFiles(tmp_path / "launch")
    old = files.write("0a1b2c3d4e5f", {"MUXTOWER_HOOK_TOKEN": "t"})
    new = files.write("5f4e3d2c1b0a", {"MUXTOWER_HOOK_TOKEN": "u"})
    now = old.stat().st_mtime
    os.utime(old, (now - LAUNCH_FILE_MAX_AGE - 1, now - LAUNCH_FILE_MAX_AGE - 1))
    assert files.sweep(now=now) == 1
    assert not old.exists() and new.exists()


def test_a_daemon_start_sweeps_launch_files_left_behind(make_app: Callable[..., FastAPI], tmp_path: Path) -> None:
    left = LaunchFiles(tmp_path / "state" / "launch").write("0a1b2c3d4e5f", {"MUXTOWER_HOOK_TOKEN": "t"})
    old = left.stat().st_mtime - LAUNCH_FILE_MAX_AGE - 1
    os.utime(left, (old, old))
    with TestClient(make_app()):  # its lifespan runs
        pass
    assert not left.exists()


def test_a_runtime_is_known_by_the_agents_binary_not_the_wrappers_python() -> None:
    from muxtower.sessions.launch_marks import runtime_started

    runtimes = {name: SimpleNamespace(config=SimpleNamespace(binary=binary)) for name, binary in
                (("scripts", "python3"), ("claude-code", "claude"))}  # fmt: skip
    command = "/usr/bin/python3 -I -S /opt/muxtower/infra/secret_env.py /state/launch/a.json -- env -u X claude --x"
    assert runtime_started(command, runtimes) is runtimes["claude-code"]  # type: ignore[arg-type]


# --- the wrapper itself, run as the pane runs it ---------------------------------------------------


def _wrap(file: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, "-I", "-S", secret_env.__file__, str(file), "--", *argv],
        capture_output=True, text=True, timeout=20, env={"PATH": os.environ.get("PATH", "")},
    )  # fmt: skip


def test_the_wrapper_exports_the_values_removes_the_file_and_execs(tmp_path: Path) -> None:
    file = LaunchFiles(tmp_path / "launch").write("0a1b2c3d4e5f", {"MUXTOWER_HOOK_TOKEN": "tok-123"})
    done = _wrap(file, sys.executable, "-c", "import os; print(os.environ['MUXTOWER_HOOK_TOKEN'], os.getppid())")
    assert done.returncode == 0, done.stderr
    assert done.stdout.split()[0] == "tok-123"
    assert not file.exists()


@pytest.mark.parametrize("problem", ["missing", "readable by others", "not json"])
def test_the_wrapper_refuses_a_bad_file_without_running_the_agent(tmp_path: Path, problem: str) -> None:
    file = LaunchFiles(tmp_path / "launch").write("0a1b2c3d4e5f", {"MUXTOWER_HOOK_TOKEN": "tok-123"})
    if problem == "missing":
        file.unlink()
    elif problem == "readable by others":
        file.chmod(0o644)
    else:
        file.write_text("[")
    ran = tmp_path / "ran"
    done = _wrap(file, sys.executable, "-c", f"open({str(ran)!r}, 'w')")
    assert done.returncode == 127 and not ran.exists()
    assert "tok-123" not in done.stderr and "launch file" in done.stderr
    assert not file.exists()  # whatever was wrong with it, it does not stay


# --- the harnesses' own files


def _harness_files(launch_args: Callable[[HookLaunch], list[str]], folder: Path) -> dict[str, Path]:
    launch_args(
        HookLaunch("s1", "tok-hook-5e1d", "http://127.0.0.1:8731/v1/hooks/x", folder, "http://127.0.0.1:8731/v1/mcp")
    )
    return {path.name: path for path in folder.iterdir()}


@pytest.mark.parametrize("harness", [ClaudeCodeHooks, CodexHooks])
def test_a_harness_file_is_0600_from_the_start_under_any_umask(harness: type, tmp_path: Path) -> None:
    created: list[int] = []
    real_open = os.open

    def watched(path: Any, flags: int, mode: int = 0o777, *args: Any, **kwargs: Any) -> int:
        if flags & os.O_CREAT:  # what it is made with: never looser, never chmod-ed tighter afterwards
            created.append(mode)
            assert flags & os.O_EXCL, "made fresh, never into a file someone else made first"
        return real_open(path, flags, mode, *args, **kwargs)

    old = os.umask(0)  # the loosest umask: the mode it is made with is all that keeps it private
    try:
        with mock.patch("os.open", watched), mock.patch.object(Path, "chmod", side_effect=AssertionError("chmod")):
            files = _harness_files(harness().launch_args, tmp_path / "hooks")
    finally:
        os.umask(old)
    assert created and all(mode == 0o600 for mode in created)
    for path in files.values():
        if "tok-hook-5e1d" in path.read_text():
            assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_a_harness_file_written_again_replaces_a_looser_one(tmp_path: Path) -> None:
    folder = tmp_path / "hooks"
    folder.mkdir()
    old = folder / "s1.relay.json"
    old.write_text("{}")
    old.chmod(0o644)  # left by an older version, or by someone else
    _harness_files(ClaudeCodeHooks().launch_args, folder)
    assert stat.S_IMODE(old.stat().st_mode) == 0o600 and "tok-hook-5e1d" in old.read_text()
    assert not [p for p in folder.iterdir() if p.name.startswith(".")]  # no temporary file left


def test_claude_codes_mcp_config_holds_no_token_only_the_variable(tmp_path: Path) -> None:
    files = _harness_files(ClaudeCodeHooks().launch_args, tmp_path / "hooks")
    config = json.loads(files["s1.mcp.json"].read_text())
    headers = next(iter(config["mcpServers"].values()))["headers"]
    # Claude Code expands it in --mcp-config headers (checked against 2.1.346); the value is in its environment
    assert headers == {"Authorization": "Bearer ${MUXTOWER_MCP_TOKEN}"}
    assert session_token("s1", "tok-hook-5e1d") not in files["s1.mcp.json"].read_text()


def test_an_unexpanded_mcp_token_is_refused_and_told_once_never_echoed(
    make_app: Callable[..., FastAPI], caplog: pytest.LogCaptureFixture
) -> None:
    client = TestClient(make_app())
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    for bearer in ("${MUXTOWER_MCP_TOKEN}", "${MUXTOWER_MCP_TOKEN}", "not-a-token-9f8e"):
        with caplog.at_level("WARNING", logger="muxtower.mcp"):
            answer = client.post("/v1/mcp", json=call, headers={"Authorization": f"Bearer {bearer}"})
        assert answer.status_code == 401
    told = [r.getMessage() for r in caplog.records if r.name == "muxtower.mcp"]
    assert told == ["the agent sent its MCP token unexpanded: its runtime no longer expands ${VAR} in --mcp-config"]
    assert "not-a-token-9f8e" not in caplog.text


def test_unfinished_hook_file_writes_are_swept_with_the_launch_files(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    hooks = app.state.sessions.hook_files
    hooks.mkdir(parents=True, exist_ok=True)
    old, fresh, kept = hooks / ".s1.relay.json.0a1b2c3d", hooks / ".s2.mcp.json.4e5f6a7b", hooks / "s1.relay.json"
    for path in (old, fresh, kept):
        path.write_text("{}")
    past = old.stat().st_mtime - LAUNCH_FILE_MAX_AGE - 5
    os.utime(old, (past, past))
    os.utime(kept, (past, past))  # a session's own file, however old: never a temporary one
    app.state.sessions.sweep_leftovers()
    assert not old.exists() and fresh.exists() and kept.exists()


def test_a_daemon_start_sweeps_unfinished_hook_file_writes(tmp_path: Path, make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    hooks = app.state.sessions.hook_files
    hooks.mkdir(parents=True, exist_ok=True)
    left = hooks / ".s1.codex.json.deadbeef"
    left.write_text("{}")
    past = left.stat().st_mtime - LAUNCH_FILE_MAX_AGE - 5
    os.utime(left, (past, past))
    with TestClient(app):
        pass
    assert not left.exists()


def test_unfinished_concierge_file_writes_are_swept_too(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()  # the concierge off: what it left from when it was on goes all the same
    folder = app.state.sessions.config.state_dir / "concierge"
    folder.mkdir(parents=True)
    left, own = folder / ".mcp.json.0a1b2c3d", folder / "mcp.json"
    for path in (left, own):
        path.write_text("{}")
        past = path.stat().st_mtime - LAUNCH_FILE_MAX_AGE - 5
        os.utime(path, (past, past))
    app.state.sessions.sweep_leftovers()
    assert not left.exists() and own.exists()
