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

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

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
    from muxtower.sessions.reconcile import runtime_started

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
