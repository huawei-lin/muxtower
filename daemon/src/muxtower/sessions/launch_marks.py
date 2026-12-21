"""Identify a launched pane and its runtime from the marks left at startup."""

import os
import shlex

from muxtower.runtimes.spec import Runtime
from muxtower.sessions.launch_files import unwrapped
from muxtower.terminal.ports import LaunchMarks

LAUNCHED_PREFIX = "mxt-"  # muxtower's tmux sessions: mxt-<the session id's first 8> (`SessionService.launch`)
SESSION_ENV = "MUXTOWER_SESSION_ID"


def ours(marks: LaunchMarks) -> str | None:
    """The id of the session muxtower started this pane for, from what it left on it; None if it is not one."""
    session_id = marks.env.get(SESSION_ENV, "")
    good = len(session_id) >= 8 and session_id.isalnum()
    return session_id if good and marks.session_name == f"{LAUNCHED_PREFIX}{session_id[:8]}" else None


def runtime_started(command: str, runtimes: dict[str, Runtime]) -> Runtime | None:
    """The runtime whose binary a pane was started with (`env -u … claude …` too)."""
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    by_binary = {rt.config.binary: rt for rt in runtimes.values()}
    found = (os.path.basename(w) for w in unwrapped(words))  # never the wrapper's Python (a `python3` runtime)
    return next((by_binary[w] for w in found if w in by_binary), None)
