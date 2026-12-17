"""An Antigravity CLI session's conversation, read from its transcript file.

Antigravity writes every step of a conversation to
`~/.gemini/antigravity-cli/brain/<conversationId>/.system_generated/logs/transcript_full.jsonl`
(and compact `transcript.jsonl`), one JSON object per line with `type` (`USER_INPUT`,
`PLANNER_RESPONSE`, `GENERIC`), `content`, `tool_calls`, and `created_at`."""

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from muxtower.agent_text import describe_tool_input, truncate
from muxtower.claude_conversation import SLOTS
from muxtower.sessions.inline import Finding, with_files
from muxtower.sessions.models import ConversationItem, ConversationItemKind, ItemStatus

MAX_ITEMS = 2000
LAST_REPLY_TAIL_BYTES = 262_144
TRANSCRIPT_NAMES = frozenset({"transcript.jsonl", "transcript_full.jsonl"})


def conversation_id(path: str) -> str | None:
    """The conversation UUID from `.../<uuid>/.system_generated/logs/transcript[_full].jsonl`."""
    file = Path(path)
    if len(file.parts) < 4 or file.parts[-3:-1] != (".system_generated", "logs") or file.name not in TRANSCRIPT_NAMES:
        return None
    cid = file.parent.parent.parent.name
    try:
        return cid if str(UUID(cid)) == cid else None
    except ValueError:
        return None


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


def _at(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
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


def _media_paths(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [
        str(entry.get("uri"))
        for entry in raw
        if isinstance(entry, dict) and isinstance(entry.get("uri"), str) and entry["uri"].strip()
    ]


class AntigravityTranscript(Finding):
    """Antigravity transcript lines -> conversation items, in the order written."""

    def __init__(self) -> None:
        self.items: dict[int, ConversationItem] = {}
        self._seq = 0
        self._pending_thinking: list[str] = []

    def _note_thinking(self, text: str | None) -> None:
        if text and (not self._pending_thinking or self._pending_thinking[-1] != text):
            self._pending_thinking.append(text)

    def _take_thinking(self) -> str | None:
        if not self._pending_thinking:
            return None
        joined = "\n\n".join(self._pending_thinking)
        self._pending_thinking.clear()
        return joined

    @property
    def last_reply(self) -> str | None:
        for seq in sorted(self.items, reverse=True):
            if self.items[seq].kind == ConversationItemKind.REPLY:
                return self.items[seq].text
        return None

    def after(self, seq: int, limit: int) -> list[ConversationItem]:
        newer = [self.items[s] for s in sorted(self.items) if s > seq]
        return newer[-limit:] if seq == 0 else newer[:limit]

    def feed_lines(self, lines: list[bytes]) -> list[ConversationItem]:
        touched: dict[int, ConversationItem] = {}
        for line in lines:
            self._seq += 1
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, dict):
                continue
            for offset, item in enumerate(self._apply(record), 1):
                seq = self._seq * SLOTS + offset
                placed = item.model_copy(update={"seq": seq})
                self.items[seq] = placed
                touched[seq] = placed
        for seq in sorted(self.items)[:-MAX_ITEMS]:
            del self.items[seq]
        return [touched[s] for s in sorted(touched)]

    def _apply(self, record: dict[str, Any]) -> list[ConversationItem]:
        kind = record.get("type")
        at = _at(record.get("created_at"))
        if record.get("status") in ("ERROR", "FAILED") or kind == "ERROR":
            raw = record.get("content")
            text = raw.strip() if isinstance(raw, str) else ""
            return [
                ConversationItem(
                    seq=0,
                    at=at,
                    kind=ConversationItemKind.RESULT,
                    status=ItemStatus.ERROR,
                    text=truncate(text) if text else "Tool or model request failed",
                )
            ]
        if kind == "USER_INPUT" and record.get("source") in (None, "USER_EXPLICIT"):
            raw = record.get("content")
            text = _extract_user_request(raw) if isinstance(raw, str) else ""
            media = _media_paths(record.get("media"))
            if text or media:
                self._pending_thinking.clear()
                prompt = ConversationItem(seq=0, at=at, kind=ConversationItemKind.PROMPT, text=text or None)
                return [with_files(prompt, media)]
            return []
        if kind != "PLANNER_RESPONSE":
            return []
        emitted: list[ConversationItem] = []
        raw_thinking = record.get("thinking")
        self._note_thinking(raw_thinking.strip() if isinstance(raw_thinking, str) and raw_thinking.strip() else None)
        raw_content = record.get("content")
        if isinstance(raw_content, str) and (text := raw_content.strip()):
            emitted.append(
                ConversationItem(
                    seq=0, at=at, kind=ConversationItemKind.REPLY, text=text, thinking=self._take_thinking()
                )
            )
        tool_calls = record.get("tool_calls")
        if isinstance(tool_calls, list):
            for call in tool_calls:
                if not isinstance(call, dict):
                    continue
                name = call.get("name")
                if not isinstance(name, str) or not name:
                    continue
                what = describe_tool_input(_decode_args(call.get("args")))
                emitted.append(
                    ConversationItem(
                        seq=0,
                        at=at,
                        kind=ConversationItemKind.TOOL,
                        tool_name=name,
                        text=what,
                        thinking=self._take_thinking(),
                        status=ItemStatus.DONE,
                    )
                )
        return emitted
