"""Antigravity's public conversation log. Never surface injected context; attach reasoning as collapsible thinking."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from muxtower.agent_text import truncate
from muxtower.claude_conversation import SLOTS
from muxtower.sessions.inline import Finding, with_files
from muxtower.sessions.models import ConversationItem, ConversationItemKind, ItemStatus


def conversation_id(path: str) -> str | None:
    if not path.endswith("/transcript.jsonl"):
        return None
    file = Path(path)
    if file.parts[-3:] != (".system_generated", "logs", "transcript.jsonl"):
        return None
    cid = file.parent.parent.parent.name
    try:
        return cid if str(UUID(cid)) == cid else None
    except ValueError:
        return None


def transcript(cid: object, reported: object) -> str | None:
    if not isinstance(cid, str) or not isinstance(reported, str) or "\x00" in reported:
        return None
    root = Path.home() / ".gemini/antigravity-cli/brain"
    path = Path(reported).expanduser() if reported.startswith("~/") else Path(reported)
    if path.name not in ("transcript.jsonl", "transcript_full.jsonl"):
        return None
    target = path.with_name("transcript.jsonl")
    if conversation_id(str(target)) != cid or target.parent.parent.parent.parent != root:
        return None
    try:
        if target.resolve() != root.resolve() / target.relative_to(root):
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    return str(target)


def detail(args: object) -> str | None:
    if isinstance(args, dict):
        for key in ("Path", "AbsolutePath", "TargetFile", "CommandLine", "Query", "Url"):
            value = args.get(key)
            if isinstance(value, str):
                return truncate(value.strip('"'))
    return None


class AgyTranscript(Finding):
    def __init__(self) -> None:
        self.items: dict[int, ConversationItem] = {}
        self._seq = 0

    def after(self, seq: int, limit: int) -> list[ConversationItem]:
        items = [item for n, item in self.items.items() if n > seq]
        return items[:limit] if seq else items[-limit:]

    def feed_lines(self, lines: list[bytes]) -> list[ConversationItem]:
        added = []
        for line in lines:
            self._seq += 1
            try:
                row = json.loads(line)
            except ValueError:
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
        except ValueError:
            at = None
        seq = self._seq * SLOTS
        content = row.get("content")
        text = content.strip() if isinstance(content, str) else ""
        kind = row.get("type")
        if row.get("status") in ("ERROR", "FAILED") or kind == "ERROR":
            return [
                ConversationItem(
                    seq=seq,
                    at=at,
                    kind=ConversationItemKind.RESULT,
                    status=ItemStatus.ERROR,
                    text=truncate(text) if text else "Tool or model request failed",
                )
            ]
        if kind == "USER_INPUT":
            if text.startswith("<USER_REQUEST>"):
                text = text.removeprefix("<USER_REQUEST>").partition("</USER_REQUEST>")[0].strip()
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
        if isinstance(calls, list):
            for i, call in enumerate(calls[: SLOTS - 1], 1):
                if isinstance(call, dict) and isinstance(call.get("name"), str):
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
        return items
