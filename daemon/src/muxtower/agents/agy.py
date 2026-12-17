"""Antigravity's public conversation log. Never surface thinking or injected context."""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from muxtower.agent_text import describe_tool_input, truncate
from muxtower.claude_conversation import SLOTS
from muxtower.sessions.inline import Finding
from muxtower.sessions.models import ConversationItem, ConversationItemKind, ItemStatus

MAX_ITEMS = 2000
LAST_REPLY_TAIL_BYTES = 262_144
TRANSCRIPT_NAMES = frozenset({"transcript.jsonl", "transcript_full.jsonl"})


def conversation_id(path: str) -> str | None:
    file = Path(path)
    if len(file.parts) < 4 or file.parts[-3:-1] != (".system_generated", "logs") or file.name not in TRANSCRIPT_NAMES:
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
    if path.name not in TRANSCRIPT_NAMES:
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


def last_reply_in(path: str, tail_bytes: int = LAST_REPLY_TAIL_BYTES) -> str | None:
    """Return the most recent PLANNER_RESPONSE reply text near the tail of an Antigravity transcript."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > tail_bytes:
                f.seek(size - tail_bytes)
                f.readline()  # skip partial first line
            lines = f.read().splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict) or record.get("type") != "PLANNER_RESPONSE":
            continue
        raw = record.get("content")
        if isinstance(raw, str) and (text := raw.strip()):
            return text
    return None


def _decode_args(raw: Any) -> dict[str, Any]:
    """Antigravity records tool call arguments as JSON-encoded strings; unwrap them for display."""
    if not isinstance(raw, dict):
        return {}
    decoded: dict[str, Any] = {}
    for key, value in raw.items():
        if isinstance(value, str):
            try:
                decoded[key] = json.loads(value)
            except ValueError:
                decoded[key] = value
        else:
            decoded[key] = value
    return decoded


def detail(args: object) -> str | None:
    if isinstance(args, dict):
        decoded = _decode_args(args)
        if described := describe_tool_input(decoded):
            return described
        for key in ("Path", "AbsolutePath", "TargetFile", "CommandLine", "Query", "Url"):
            value = decoded.get(key)
            if isinstance(value, str) and value:
                return truncate(value.strip('"'))
    return None


def _at(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _extract_user_request(text: str) -> str:
    start_tag = "<USER_REQUEST>"
    end_tag = "</USER_REQUEST>"
    start = text.find(start_tag)
    if start != -1:
        end = text.find(end_tag, start + len(start_tag))
        if end != -1:
            return text[start + len(start_tag) : end].strip()
    return text.strip()


class AgyTranscript(Finding):
    def __init__(self) -> None:
        self.items: dict[int, ConversationItem] = {}
        self._seq = 0

    @property
    def last_reply(self) -> str | None:
        for seq in sorted(self.items, reverse=True):
            if self.items[seq].kind == ConversationItemKind.REPLY:
                return self.items[seq].text
        return None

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
        for seq in list(self.items)[:-MAX_ITEMS]:
            del self.items[seq]
        return added

    def _items(self, row: dict[str, Any]) -> list[ConversationItem]:
        at = _at(row.get("created_at"))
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
            source = row.get("source")
            if source is not None and source != "USER_EXPLICIT":
                return []
            extracted = _extract_user_request(text)
            if not extracted:
                return []
            return [ConversationItem(seq=seq, at=at, kind=ConversationItemKind.PROMPT, text=extracted)]
        if kind != "PLANNER_RESPONSE":
            return []
        items = []
        if text:
            items.append(ConversationItem(seq=seq, at=at, kind=ConversationItemKind.REPLY, text=text))
        calls = row.get("tool_calls")
        if isinstance(calls, list):
            for i, call in enumerate(calls[: SLOTS - 1], 1):
                if isinstance(call, dict) and isinstance(call.get("name"), str) and call["name"]:
                    items.append(
                        ConversationItem(
                            seq=seq + i,
                            at=at,
                            kind=ConversationItemKind.TOOL,
                            tool_name=call["name"],
                            text=detail(call.get("args")),
                            status=ItemStatus.DONE,
                        )
                    )
        return items
