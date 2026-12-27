"""Antigravity's conversation log. Never surface injected context; attach reasoning as collapsible thinking."""

import json
from datetime import datetime
from typing import Any

from muxtower.agent_text import truncate
from muxtower.agents.agy_files import conversation_id as conversation_id
from muxtower.agents.agy_files import transcript as transcript
from muxtower.claude_conversation import SLOTS
from muxtower.sessions.inline import Finding, with_files
from muxtower.sessions.models import ConversationItem, ConversationItemKind, ItemStatus


def argument(value: object) -> str | None:
    """The public log encodes each string argument as a JSON string; the whole one keeps it as it is, which may
    itself begin with a quote."""
    if isinstance(value, str) and value.startswith('"'):
        try:
            decoded = json.loads(value)
        except (ValueError, RecursionError):
            decoded = None
        if isinstance(decoded, str):
            value = decoded
    return value if isinstance(value, str) and value and "\x00" not in value else None


def detail(args: object) -> str | None:
    if not isinstance(args, dict):
        return None
    for key in (
        "CommandLine",
        "Path",
        "AbsolutePath",
        "TargetFile",
        "Query",
        "query",
        "Url",
        "url",
        "Prompt",
        "prompt",
        "Description",
        "Role",
        "brief",
        "toolSummary",
    ):
        if value := argument(args.get(key)):
            return truncate(value)
    if (action := argument(args.get("Action") or args.get("action"))) is not None:
        target = argument(args.get("TaskId") or args.get("name"))
        return truncate(f"{action} {target}" if target else action)
    if isinstance(questions := args.get("questions"), list) and questions:
        first = questions[0]
        q_text = argument(first.get("question")) if isinstance(first, dict) else argument(first)
        if q_text:
            return truncate(q_text)
    if isinstance(steps := args.get("steps"), list) and steps:
        active = next(
            (argument(s.get("title")) for s in steps if isinstance(s, dict) and s.get("status") == "in_progress"),
            None,
        )
        if active:
            return truncate(active)
        done = sum(1 for s in steps if isinstance(s, dict) and s.get("status") == "done")
        return truncate(f"{done}/{len(steps)} steps")
    return None


def planner(row: dict[str, Any]) -> bool:
    return row.get("type") == "PLANNER_RESPONSE" and row.get("source") in (None, "MODEL")


def working_dir(entry: Any) -> str | None:
    """A tool's explicit folder, never inferred from shell text."""
    if not isinstance(entry, dict) or not planner(entry):
        return None
    calls = entry.get("tool_calls")
    if isinstance(calls, list):
        for call in reversed(calls):
            if (
                isinstance(call, dict)
                and call.get("name") == "run_command"
                and isinstance(args := call.get("args"), dict)
            ):
                cwd = argument(args.get("Cwd", args.get("cwd")))
                if cwd and cwd.startswith("/") and ".." not in cwd.split("/"):
                    return cwd
    return None


def _request(text: str) -> str:
    start, end = "<USER_REQUEST>", "</USER_REQUEST>"
    if start in text:
        body, closed, _ = text.partition(start)[2].partition(end)
        return body.strip() if closed and start not in body else ""
    return text.partition("<ADDITIONAL_METADATA>")[0].strip() if end not in text else ""


class AgyTranscript(Finding):
    def __init__(self) -> None:
        self.items: dict[int, ConversationItem] = {}
        self._seq = 0
        self._ended = False  # the agent said its last word of a turn (it called no tool with it)
        self._woken = False  # a system message (a finished task, a timer) then started a turn of its own

    def after(self, seq: int, limit: int) -> list[ConversationItem]:
        items = [item for n, item in self.items.items() if n > seq]
        return items[:limit] if seq else items[-limit:]

    def feed_lines(self, lines: list[bytes]) -> list[ConversationItem]:
        added = []
        for line in lines:
            self._seq += 1
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(row, dict):
                added.extend(self._items(row))
        self.items.update((item.seq, item) for item in added)
        for seq in list(self.items)[:-2000]:
            del self.items[seq]
        return added

    def _items(self, row: dict[str, Any]) -> list[ConversationItem]:
        try:
            at = datetime.fromisoformat(str(row.get("created_at")))
        except (ValueError, RecursionError):
            at = None
        seq = self._seq * SLOTS
        content = row.get("content")
        text = content.strip() if isinstance(content, str) else ""
        kind = row.get("type")
        if kind in ("SYSTEM_MESSAGE", "USER_INPUT") and row.get("source") == "SYSTEM":
            self._woken = self._woken or self._ended
            return []
        if kind == "USER_INPUT" and row.get("source") not in (None, "USER_EXPLICIT"):
            return []
        if kind not in ("USER_INPUT", "ERROR") and not planner(row):
            return []
        if kind == "ERROR" and row.get("source") not in (None, "MODEL"):
            return []
        if kind == "ERROR" or row.get("status") in ("ERROR", "FAILED"):
            return [
                ConversationItem(
                    seq=seq,
                    at=at,
                    kind=ConversationItemKind.RESULT,
                    status=ItemStatus.ERROR,
                    text=truncate(text) if kind == "ERROR" and text else "Tool or model request failed",
                )
            ]
        if kind == "USER_INPUT":
            text = _request(text)
            media_paths: list[str] = []
            raw_media = row.get("media")
            if isinstance(raw_media, list):
                for entry in raw_media:
                    if isinstance(entry, dict):
                        for key in ("uri", "path", "file_path"):
                            if isinstance(val := entry.get(key), str) and val.strip():
                                media_paths.append(val)
                                break
            if not text and not media_paths:
                return []
            self._ended = self._woken = False
            prompt = ConversationItem(seq=seq, at=at, kind=ConversationItemKind.PROMPT, text=text or None)
            return [with_files(prompt, media_paths)]
        if kind != "PLANNER_RESPONSE":
            return []
        raw_thinking = row.get("thinking")
        if not isinstance(raw_thinking, str):
            raw_thinking = row.get("thought")
        thinking: str | None = raw_thinking.strip() if isinstance(raw_thinking, str) and raw_thinking.strip() else None
        items = []
        if text:
            items.append(
                ConversationItem(seq=seq, at=at, kind=ConversationItemKind.REPLY, text=text, thinking=thinking)
            )
            thinking = None
        calls = row.get("tool_calls")
        self._ended = bool(text) and not calls
        if isinstance(calls, list):
            for i, call in enumerate(calls[: SLOTS - 1], 1):
                if isinstance(call, dict) and isinstance(call.get("name"), str) and call["name"].strip():
                    items.append(
                        ConversationItem(
                            seq=seq + i,
                            at=at,
                            kind=ConversationItemKind.TOOL,
                            tool_name=call["name"],
                            text=detail(call.get("args")),
                            thinking=thinking,
                        )
                    )
                    thinking = None
        if items and self._woken:
            items[0].woken, self._woken = True, False
        return items
