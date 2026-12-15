"""Standalone command hook. Never copy prompt text or tool arguments to disk."""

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
