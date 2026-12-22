"""How a Codex rollout marks a turn's start and end, and the failure an end carries (`task_complete.error`, written
from Codex 0.145 on; a version before leaves the screen alone to say it)."""

import re
from datetime import datetime
from typing import Any

from muxtower.sessions.failures import TurnMark

TURN_STARTS = {"task_started", "turn_started"}
TURN_ENDS = {"task_complete", "turn_complete"}
ABORTED = {"turn_aborted", "task_aborted"}


def failure_of(payload: dict[str, Any]) -> str | None:
    """Why a turn that ended failed, as its `error` says; None for one that did not. One whose `error` cannot be read
    failed all the same."""
    error = payload.get("error")
    if error is None:
        return None
    said = error.get("message") if isinstance(error, dict) else error
    return said.strip() if isinstance(said, str) and said.strip() else "the turn failed"


def error_code(info: Any) -> str | None:
    """A CodexErrorInfo's name as rollouts write it: a name, or an object whose one key is the name
    ({"http_connection_failed": {…}}). The app-server writes it in camel case."""
    if isinstance(info, dict) and len(info) == 1:
        info = next(iter(info))
    return re.sub(r"(?<!^)(?=[A-Z])", "_", info).lower() if isinstance(info, str) else None


def _written(line: dict[str, Any]) -> float | None:
    try:
        at = datetime.fromisoformat(str(line.get("timestamp")))
    except ValueError:
        return None
    return at.timestamp() if at.tzinfo else None


def turn_mark(line: Any) -> TurnMark | None:
    if not isinstance(line, dict) or line.get("type") != "event_msg" or not isinstance(line.get("payload"), dict):
        return None
    payload = line["payload"]
    sub = payload.get("type")
    if sub not in TURN_STARTS | TURN_ENDS | ABORTED:
        return None
    turn = payload.get("turn_id")
    at, turn_id = _written(line), turn if isinstance(turn, str) else None
    why = failure_of(payload) if sub in TURN_ENDS else None
    if why is None:
        return TurnMark(at, turn_id, ended=sub not in TURN_STARTS)
    info = payload["error"].get("codex_error_info") if isinstance(payload["error"], dict) else None
    return TurnMark(at, turn_id, ended=True, failed=True, text=why, code=error_code(info))
