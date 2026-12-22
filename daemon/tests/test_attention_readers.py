"""Every place that asks whether a session waits for the owner. A failed turn (`AgentState.ERROR`) does, and lasts, but
no prompt is up: its agent takes the next message. A place that means "a prompt is up" asks `Session.on_prompt`. A new
reader fails here until it is listed, with what a lasting ERROR does there thought through."""

import ast
from collections import Counter
from pathlib import Path

import pytest

import muxtower
from muxtower.runtimes.models import AgentState as S
from muxtower.sessions.models import PendingAction
from tests.test_notify_text import session

ROOT = Path(muxtower.__file__).parent
NAMES = {"needs_attention", "needs_you", "ATTENTION_STATES"}

READERS: dict[str, int] = {
    "cli/main.py:cmd_status": 1,
    "listen/service.py:ListenService.context": 1,
    "listen/service.py:ListenService.due": 1,
    "mcp/describe.py:owner_mark": 2,
    "mcp/service.py:McpTools.list_sessions": 1,
    "mcp/service.py:McpTools.read_session": 1,
    "nodes/directory.py:HubDirectory.send_if_no_dialog": 1,
    "nodes/hub.py:Nodes._sessions": 1,
    "notify/models.py:Subscribe": 1,
    "notify/service.py:PushService._is_settled": 1,
    "notify/service.py:PushService.notify": 1,
    "notify/service.py:PushService.notify_done": 1,
    "notify/text.py:ended_text": 1,
    "runtimes/models.py:": 2,
    "sessions/directory.py:SessionDirectory.interrupt": 2,
    "sessions/directory.py:SessionDirectory.send_if_no_dialog": 1,
    "sessions/finished.py:Turns.news": 1,
    "sessions/fresh_start.py:FreshStarts._step": 2,
    "sessions/live.py:_hook_knows_better": 1,
    "sessions/live.py:_linked": 1,
    "sessions/live.py:_with_panel": 1,
    "sessions/live.py:merge": 1,
    "sessions/models.py:Session": 1,
    "sessions/models.py:Session.needs_you": 1,
    "sessions/models.py:Session.on_prompt": 2,
    "sessions/service.py:SessionService.refresh": 1,
    "sessions/titles.py:Titles.flush": 2,
    "sessions/turns.py:TurnWatcher.observe": 1,
    "sessions/views.py:session_view": 2,
    "sources/codex/thread.py:to_session": 1,
    "sources/remote_control/service.py:RemoteControlSource.tick": 1,
    "sources/remote_control/view.py:RcSession.waiting": 1,
    "sources/remote_control/view.py:to_session": 1,
}


def _reads(node: ast.AST) -> bool:
    if isinstance(node, ast.Attribute):
        return node.attr in NAMES and isinstance(node.ctx, ast.Load)
    if isinstance(node, ast.Name):
        return node.id in NAMES
    if isinstance(node, ast.Compare) and isinstance(node.ops[0], ast.Is | ast.IsNot):
        left, right = node.left, node.comparators[0]
        none = isinstance(right, ast.Constant) and right.value is None
        return none and isinstance(left, ast.Attribute) and left.attr == "pending"
    return False


def readers(source: str, file: str) -> Counter[str]:
    """How often each function of it reads one."""
    found: Counter[str] = Counter()

    def walk(node: ast.AST, inside: str) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            inside = f"{inside}.{node.name}" if inside else node.name
        if _reads(node):
            found[f"{file}:{inside}"] += 1
        for child in ast.iter_child_nodes(node):
            walk(child, inside)

    walk(ast.parse(source), "")
    return found


def test_every_reader_is_known() -> None:
    found: Counter[str] = Counter()
    for path in sorted(ROOT.rglob("*.py")):
        found += readers(path.read_text(), path.relative_to(ROOT).as_posix())
    assert dict(found) == READERS


@pytest.mark.parametrize(
    "line",
    ["s.needs_attention", "s.needs_you", "s.state in ATTENTION_STATES", "s.pending is not None", "s.pending is None"],
)
def test_a_new_reader_is_found(line: str) -> None:
    assert readers(f"def f(s):\n    return {line}\n", "x.py") == {"x.py:f": 1}


def test_a_failed_turn_is_no_prompt() -> None:
    pending = PendingAction(state=S.ERROR, detail="Slow down.")
    assert not session(state=S.ERROR, needs_attention=True, pending=pending).on_prompt
    assert session(state=S.NEEDS_ANSWER, needs_attention=True).on_prompt
    assert session(state=S.IDLE, pending=PendingAction(state=S.NEEDS_ANSWER)).on_prompt
    assert not session(state=S.IDLE).on_prompt
