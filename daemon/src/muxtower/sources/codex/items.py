"""A Codex thread's items (app-server protocol v2) as conversation items.

The app-server sends each item as it starts and again when it completes (`item/started`,
`item/completed`, and `thread/read` with its turns); an item keeps its seq across both. Reasoning summaries
become collapsible thinking items; a turn's end is a result. Approval and question prompts are the server's
requests, not items: the source adds them (`prompt`, `resolve`).
"""

from typing import Any

from muxtower.agent_text import truncate
from muxtower.sessions.inline import with_files
from muxtower.sessions.models import ConversationItem, ConversationItemKind, ItemStatus

MAX_ITEMS = 2000
TOOL_STATUS = {
    "inProgress": ItemStatus.RUNNING,
    "completed": ItemStatus.DONE,
    "failed": ItemStatus.ERROR,
    "declined": ItemStatus.ERROR,
}


def _text(content: Any) -> str:
    if not isinstance(content, list):
        return ""
    return "\n".join(
        str(c.get("text") or "") for c in content if isinstance(c, dict) and c.get("type") == "text"
    ).strip()


def _reasoning(item: dict[str, Any]) -> str:
    for field in (item.get("summary"), item.get("content")):
        if isinstance(field, str) and (text := field.strip()):
            return text
        if isinstance(field, list):
            parts = [
                str(p.get("text") or "").strip() if isinstance(p, dict) else str(p).strip()
                for p in field
                if isinstance(p, (str, dict))
            ]
            if text := "\n\n".join(p for p in parts if p):
                return text
    return ""


def _local_images(content: Any) -> list[str]:
    if not isinstance(content, list):
        return []
    return [
        str(c.get("path"))
        for c in content
        if isinstance(c, dict) and c.get("type") in ("localImage", "local_image") and c.get("path")
    ]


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
        self._seqs: dict[str, int] = {}  # item or request id → seq
        self._next = 0
        self._pending_thinking: list[str] = []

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

    def item(self, item: dict[str, Any], completed: bool) -> ConversationItem | None:
        """An item started or completed; None when nothing shows yet (empty start, buffered reasoning)."""
        kind, key = item.get("type"), str(item.get("id") or "")
        if kind == "userMessage":
            text = _text(item.get("content"))
            local = _local_images(item.get("content"))
            if text or local:
                self._pending_thinking.clear()
                prompt = with_files(
                    ConversationItem(seq=self._seq(key), kind=ConversationItemKind.PROMPT, text=text or None), local
                )
                return self._put(prompt)
            return None
        if kind == "reasoning":
            if (text := _reasoning(item)) and (not self._pending_thinking or self._pending_thinking[-1] != text):
                self._pending_thinking.append(text)
            return None
        if kind == "agentMessage" and (text := str(item.get("text") or "").strip()):
            seq = self._seq(key)
            existing = self.items.get(seq)
            thinking = (existing.thinking if existing else None) or self._take_thinking()
            return self._put(ConversationItem(seq=seq, kind=ConversationItemKind.REPLY, text=text, thinking=thinking))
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
