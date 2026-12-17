"""Standalone command hook, copied to the daemon's hooks directory as agy_event.py.

Keep this contract for installed hooks across upgrades. Run with no arguments under Python -I -S,
read one JSON object on stdin, return {} on stdout. With MUXTOWER_SESSION_ID and MUXTOWER_EVENT_DIR
append only event, conversationId, transcriptPath and ts to <id>.events. Never store prompts or tool
arguments. A different contract needs a new copy name, leaving the previous copy available."""

import json
import os
import re
import sys
import time
from pathlib import Path

EVENTS = ("SessionStart", "PreInvocation", "PostInvocation", "PreToolUse", "PostToolUse", "Stop")


def append() -> None:
    sid = os.environ.get("MUXTOWER_SESSION_ID", "")
    folder = os.environ.get("MUXTOWER_EVENT_DIR")
    if not folder or not re.fullmatch("[0-9a-f]{12}", sid):
        return
    body = json.load(sys.stdin)
    if not isinstance(body, dict):
        return
    event, cid, path = body.get("hookEventName"), body.get("conversationId"), body.get("transcriptPath")
    if event not in EVENTS or not isinstance(cid, str) or not isinstance(path, str):
        return
    if body.get("rootConversationId") not in (None, "", cid):
        return
    line = json.dumps(dict(event=event, conversationId=cid, transcriptPath=path, ts=time.time()))
    with (Path(folder) / f"{sid}.events").open("ab", buffering=0) as stream:
        stream.write((line + "\n").encode())


if __name__ == "__main__":
    try:
        append()
    except (OSError, ValueError):
        pass
    print("{}")
