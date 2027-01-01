"""A Codex thread's items (app-server protocol v2) as conversation items.

The app-server sends each item as it starts and again when it completes (`item/started`,
`item/completed`, and `thread/read` with its turns); an item keeps its seq across both. Reasoning summaries
become collapsible thinking items; a turn's end is a result. Approval and question prompts are the server's
requests, not items: the source adds them (`prompt`, `resolve`).
"""

from typing import Any
from uuid import uuid4

from muxtower.agent_text import strip_internal_markup, truncate
from muxtower.agents.codex.prompts import Prompts
from muxtower.sessions.models import ConversationItem, ConversationItemKind, ItemStatus

MAX_ITEMS = 2000
TOOL_STATUS = {
    "inProgress": ItemStatus.RUNNING,
    "completed": ItemStatus.DONE,
    "failed": ItemStatus.ERROR,
    "declined": ItemStatus.ERROR,
}


def _reasoning(item: dict[str, Any]) -> str:
    for field in (item.get("summary"), item.get("content")):
        if isinstance(field, str) and (text := field.strip()):
            return text
        if isinstance(field, list):
            parts = [
                str(p.get("text") or "").strip() if isinstance(p, dict) else str(p).strip()
                for p in field
                if isinstance(p, str | dict)
            ]
            if text := "\n\n".join(p for p in parts if p):
                return text
    return ""


def tool_of(item: dict[str, Any]) -> tuple[str, str | None] | None:
    """The tool an item ran and the one line that says what it did; None for items that are no tool."""
    kind = item.get("type")
    if kind == "commandExecution":
        return "exec_command", truncate(str(item.get("command") or "")) or None
    if kind == "fileChange":
        paths = [str(c.get("path")) for c in item.get("changes") or [] if isinstance(c, dict) and c.get("path")]
        return "apply_patch", truncate("\n".join(paths)) or None
    if kind == "mcpToolCall":
        return f"mcp__{item.get('server')}__{item.get('tool')}", None
    if kind == "webSearch":
        return "web_search", str(item.get("query") or "") or None
    if kind == "dynamicToolCall":
        return str(item.get("tool") or item.get("name") or "tool"), None
    return None


class ThreadItems:
    """One thread's conversation, built from its items as they come."""

    def __init__(self) -> None:
        self.items: dict[int, ConversationItem] = {}
        self.numbering = uuid4().hex[:12]  # as they come, prompts too: rebuilt, they are numbered otherwise
        self._seqs: dict[str, int] = {}  # item or request id → seq
        self._next = 0
        self._pending_thinking: list[str] = []
        self._deltas: dict[str, str] = {}  # item id → accumulated streaming reply text
        self._reasoning_deltas: dict[str, str] = {}  # item id → accumulated streaming reasoning text
        self._prompts = Prompts()

    def _take_thinking(self) -> str | None:
        if not self._pending_thinking:
            return None
        joined = "\n\n".join(self._pending_thinking)
        self._pending_thinking.clear()
        return joined

    def _seq(self, key: str) -> int:
        if key not in self._seqs:
            self._next += 1
            self._seqs[key] = self._next
        return self._seqs[key]

    def _put(self, item: ConversationItem) -> ConversationItem:
        self.items[item.seq] = item
        for seq in sorted(self.items)[:-MAX_ITEMS]:
            del self.items[seq]
        return item

    def what_it_did(self, item_id: str) -> str | None:
        """The one line that says what a tool item does, as far as it has been heard (an approval of a file
        change names no file; the item it is about does)."""
        seq = self._seqs.get(item_id)
        item = self.items.get(seq) if seq is not None else None
        return item.text if item and item.kind == ConversationItemKind.TOOL else None

    @property
    def last_reply(self) -> str | None:
        for seq in sorted(self.items, reverse=True):
            if self.items[seq].kind == ConversationItemKind.REPLY:
                return self.items[seq].text
        return None

    def after(self, seq: int, limit: int) -> list[ConversationItem]:
        newer = [self.items[s] for s in sorted(self.items) if s > seq]
        return newer[-limit:] if seq == 0 else newer[:limit]

    def delta(self, item_id: str, text_delta: str, *, reasoning: bool = False) -> ConversationItem | None:
        """Streaming text delta for an in-progress item; updates the same seq in place."""
        if not item_id or not text_delta:
            return None
        if reasoning:
            self._reasoning_deltas[item_id] = self._reasoning_deltas.get(item_id, "") + text_delta
            return None
        accumulated = self._deltas.get(item_id, "") + text_delta
        self._deltas[item_id] = accumulated
        cleaned = strip_internal_markup(accumulated).strip()
        if not cleaned:
            return None
        seq = self._seq(item_id)
        existing = self.items.get(seq)
        thinking = (existing.thinking if existing else None) or self._take_thinking()
        return self._put(ConversationItem(seq=seq, kind=ConversationItemKind.REPLY, text=cleaned, thinking=thinking))

    def item(self, item: dict[str, Any], completed: bool) -> ConversationItem | None:
        """An item started or completed; None when nothing shows yet (empty start, buffered reasoning)."""
        kind, key = item.get("type"), str(item.get("id") or "")
        if kind == "userMessage":
            content = item.get("content")
            if not completed and not content:
                return None
            self._pending_thinking.clear()
            return self._put(self._prompts.item(self._seq(key), content))
        if kind == "reasoning":
            streamed = self._reasoning_deltas.pop(key, "").strip() if completed and key else ""
            if (text := _reasoning(item) or streamed) and (
                not self._pending_thinking or self._pending_thinking[-1] != text
            ):
                self._pending_thinking.append(text)
            return None
        if kind == "agentMessage":
            streamed = self._deltas.pop(key, "") if completed and key else self._deltas.get(key, "")
            raw_text = str(item.get("text") or "") or streamed
            if text := strip_internal_markup(raw_text).strip():
                seq = self._seq(key)
                existing = self.items.get(seq)
                thinking = (existing.thinking if existing else None) or self._take_thinking()
                return self._put(
                    ConversationItem(seq=seq, kind=ConversationItemKind.REPLY, text=text, thinking=thinking)
                )
            return None
        tool = tool_of(item)
        if tool is None:
            return None
        status = TOOL_STATUS.get(str(item.get("status")), ItemStatus.DONE if completed else ItemStatus.RUNNING)
        if kind == "commandExecution" and item.get("exitCode") not in (0, None):
            status = ItemStatus.ERROR
        name, what = tool
        seq = self._seq(key)
        existing = self.items.get(seq)
        thinking = (existing.thinking if existing else None) or self._take_thinking()
        return self._put(
            ConversationItem(
                seq=seq, kind=ConversationItemKind.TOOL, tool_name=name, text=what, thinking=thinking, status=status
            )
        )

    def turn_ended(self, turn: dict[str, Any]) -> ConversationItem:
        self._pending_thinking.clear()
        status = turn.get("status")
        error = turn.get("error") if isinstance(turn.get("error"), dict) else None
        text = (error or {}).get("message") or (status if status not in ("completed", None) else None)
        done = ItemStatus.DONE if status == "completed" else ItemStatus.ERROR
        seq = self._seq(f"turn:{turn.get('id')}")
        return self._put(ConversationItem(seq=seq, kind=ConversationItemKind.RESULT, text=text, status=done))

    def prompt(
        self, request_id: str, kind: ConversationItemKind, text: str | None, tool_name: str | None
    ) -> ConversationItem:
        """A server request waiting for the owner: an approval or a question."""
        seq = self._seq(f"request:{request_id}")
        return self._put(
            ConversationItem(seq=seq, kind=kind, text=text, tool_name=tool_name, status=ItemStatus.PENDING)
        )

    def resolve(self, request_id: str, status: ItemStatus) -> ConversationItem | None:
        seq = self._seqs.get(f"request:{request_id}")
        item = self.items.get(seq) if seq is not None else None
        return (
            self._put(item.model_copy(update={"status": status}))
            if item and item.status == ItemStatus.PENDING
            else None
        )
