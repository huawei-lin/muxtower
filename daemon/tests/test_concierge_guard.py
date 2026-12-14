"""The concierge's tool guard (`hooks/guard.py`): a PreToolUse hook on its session alone that blocks, by exit code 2,
every tool call but muxtower's and the reviewed few its runtime's [concierge] allows, whatever else the agent was
given (Claude in Chrome, a claude.ai connector, the owner's allow rules); it fails closed. Made-up data only."""

import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict
from muxtower.hooks.guard import BLOCK, GUARD, decide, guard_command
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.models import CreateSession
from muxtower.sessions.service import guarded_tools
from tests.fakes import FakePane, FakeTmux
from tests.test_inbox_mcp import _token_of
from tests.test_teams import _tool

ALLOWED = ["mcp__muxtower__*", "ToolSearch"]
DENIED = ["mcp__claude-in-chrome__navigate", "mcp__claude_ai_Gmail__x", "Bash", "Frobnicate", "mcp__muxtower"]


def _target(tmp_path: Path, allowed: list[str] = ALLOWED) -> Path:
    target = tmp_path / "s1.guard.json"
    target.write_text(json.dumps({"allowed": allowed}))
    return target


def _event(tool: str) -> bytes:
    return json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {}}).encode()


def _run(command: str, tool: str) -> subprocess.CompletedProcess[bytes]:
    """The guard as Claude Code runs it: its command line in a shell, the event on stdin."""
    return subprocess.run(["/bin/sh", "-c", command], input=_event(tool), capture_output=True, timeout=30)  # noqa: S603


def test_muxtowers_tools_go_on_and_every_other_is_blocked(tmp_path: Path) -> None:
    target = _target(tmp_path)
    for tool in ("mcp__muxtower__approve", "mcp__muxtower__list_sessions", "ToolSearch"):
        assert decide(str(target), _event(tool)) is None, tool
    for tool in DENIED:
        why = decide(str(target), _event(tool))
        assert why is not None and tool in why, tool


@pytest.mark.skipif(sys.platform == "win32", reason="a POSIX shell command line")
def test_the_hook_blocks_with_exit_code_2_and_says_why(tmp_path: Path) -> None:
    command = guard_command(_target(tmp_path))
    assert _run(command, "mcp__muxtower__approve").returncode == 0
    blocked = _run(command, "mcp__claude-in-chrome__navigate")
    assert blocked.returncode == BLOCK and b"muxtower's tools only" in blocked.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="a POSIX shell command line")
def test_it_fails_closed(tmp_path: Path) -> None:
    """No file, a file it cannot read, an event that is not a tool call, an interpreter that is gone: blocked."""
    assert decide(str(tmp_path / "missing.json"), _event("mcp__muxtower__approve")) is not None
    (tmp_path / "bad.json").write_text("{")
    assert decide(str(tmp_path / "bad.json"), _event("mcp__muxtower__approve")) is not None
    assert decide(str(_target(tmp_path)), b"not json") is not None
    assert decide(str(_target(tmp_path)), b'{"tool_name": 3}') is not None
    gone = guard_command(_target(tmp_path)).replace(sys.executable, str(tmp_path / "no-python"), 1)
    assert _run(gone, "mcp__muxtower__approve").returncode == BLOCK
    assert GUARD.name == "guard.py"


def _settings(pane: FakePane) -> dict[str, list[dict[str, object]]]:
    hooks: dict[str, list[dict[str, object]]] = json.loads(
        Path(pane.argv[pane.argv.index("--settings") + 1]).read_text()
    )["hooks"]
    return hooks


def _pane(tmux: FakeTmux, session_id: str) -> FakePane:
    return next(p for p in tmux.panes.values() if p.info.session_name == f"mxt-{session_id[:8]}")


def _concierge(make_app: Callable[..., FastAPI], tmp_path: Path) -> FastAPI:
    app = make_app(**{"concierge.enabled": True, "concierge.cwd": tmp_path / "c"})
    assert app.state.concierge.ensure() is True
    return app


def test_the_concierges_hooks_guard_it_and_no_other_sessions(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = _concierge(make_app, tmp_path)
    hooks = _settings(_pane(tmux, str(app.state.concierge.session_id)))
    first = hooks["PreToolUse"][0]["hooks"][0]  # type: ignore[index]
    assert "guard.py" in first["command"] and first["onFailure"] == "block" and "matcher" not in hooks["PreToolUse"][0]
    target = Path(first["command"].split(" || ")[0].split()[-1].strip("'"))
    assert json.loads(target.read_text()) == {"allowed": ALLOWED}  # the runtime's [concierge] allowed_tools
    assert target.stat().st_mode & 0o777 == 0o600
    worker = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker"))
    other = _settings(_pane(tmux, worker.id))
    assert not any("guard.py" in json.dumps(entry) for entry in other["PreToolUse"])  # unaffected


def test_a_concierge_restored_or_started_again_is_guarded_again(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    """Which session is the concierge comes from its record (`is_concierge`), so its hooks keep the guard
    when muxtower writes them again (a record restored while its agent ran on)."""
    app = _concierge(make_app, tmp_path)
    sessions, concierge_id = app.state.sessions, str(app.state.concierge.session_id)
    assert sessions.is_concierge(concierge_id) and not sessions.is_concierge("someone-else")
    pane = _pane(tmux, concierge_id)
    settings = Path(pane.argv[pane.argv.index("--settings") + 1])
    settings.write_text("{}")
    record = sessions.repo.get(concierge_id)
    sessions.restore(record, sessions.resolve_runtime(record.runtime), "a-hook-token", True)
    assert "guard.py" in json.dumps(json.loads(settings.read_text())["hooks"]["PreToolUse"][0])


def test_a_runtime_whose_hooks_cannot_guard_never_starts_the_concierge() -> None:
    runtimes = load_runtimes(None)
    assert guarded_tools(runtimes["codex"], concierge=False) is None
    with pytest.raises(Conflict, match="cannot keep the concierge"):
        guarded_tools(runtimes["codex"], concierge=True)
    assert guarded_tools(runtimes["claude-code"], concierge=True) == tuple(ALLOWED)


def test_the_concierge_cannot_answer_its_own_prompts(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    """approve and deny on its own session are refused: an allow it could grant itself would undo the guard."""
    app = _concierge(make_app, tmp_path)
    concierge_id = str(app.state.concierge.session_id)
    own = _token_of(tmux, app.state.directory.get(concierge_id).tmux_session)
    client = TestClient(app)
    assert _tool(client, own, "approve", session_id=concierge_id) == "ERROR that is you, the concierge"
    assert _tool(client, own, "deny", session_id=concierge_id) == "ERROR that is you, the concierge"
