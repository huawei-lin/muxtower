"""One OpenCode session's conversation as conversation items, built from its messages and their parts: read whole at
a resync (`GET /session/{id}/message`), then kept by its events (`message.updated`, `message.part.updated`,
`message.part.delta`). A part keeps its seq across its updates; at most `MAX_ITEMS` are kept.

| part | item |
|---|---|
| user `text` (not synthetic or ignored) | PROMPT |
| assistant `text` | REPLY |
| `tool` | TOOL: running, done or error; its title, else a one-liner of its input |
| `subtask`, `agent` | TOOL "task" |
| `file` image | its message's kind, the image inline (data URL: served by content, `inline`) |
| other `file` | its message's kind, "file: <name>" |
| `patch` | TOOL "edited N files" |
| `compaction` | TOOL "compaction" |
| `reasoning`, `step-*`, `snapshot`, `retry` | not shown |
| an assistant message's end (not a tool call's) | RESULT: done, or error with its name |

Permission requests and questions are the server's, not parts: the tracker adds them (`prompt`, `resolve`)."""

import base64
import binascii
from typing import Any
from uuid import uuid4

from muxtower.agent_text import truncate
from muxtower.sessions.models import (
    ConversationItem,
    ConversationItemKind,
    ItemStatus,
    MediaKind,
    MediaRef,
    MediaSource,
)

MAX_ITEMS = 2000
TOOL_STATUS = {"pending": ItemStatus.RUNNING, "running": ItemStatus.RUNNING, "completed": ItemStatus.DONE,
               "error": ItemStatus.ERROR}  # fmt: skip
HIDDEN = frozenset({"reasoning", "step-start", "step-finish", "snapshot", "retry"})
TOOL_CALLS = "tool-calls"  # an assistant message that ends by calling tools: the turn goes on


def _obj(found: Any) -> dict[str, Any]:
    return found if isinstance(found, dict) else {}


WHAT_KEYS = ("command", "filePath", "path", "pattern", "url", "query", "description")  # OpenCode's tool inputs


def _what(tool_input: Any) -> str | None:
    """The one thing a tool call's input says it does (its command, its file…)."""
    found = next((v for k in WHAT_KEYS if isinstance(v := _obj(tool_input).get(k), str) and v), None)
    return truncate(found) if found else None


def _image(url: Any, mime: str) -> str | None:
    """The base64 of a data URL of an image, if it is one (never fetched from anywhere)."""
    prefix = f"data:{mime};base64,"
    if not isinstance(url, str) or not url.startswith(prefix):
        return None
    data = url[len(prefix) :]
    try:
        base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        return None
    return data


class OpenCodeItems:
    def __init__(self, thread: str) -> None:
        self.thread = thread  # the OpenCode session these are of (`Conversation.thread`)
        self.items: dict[int, ConversationItem] = {}
        self.numbering = uuid4().hex[:12]  # as they come, prompts too: rebuilt, they are numbered otherwise
        self.roles: dict[str, str] = {}  # message id → user | assistant
        self.parts: dict[str, dict[str, Any]] = {}  # part id → the part, as last heard (deltas applied)
        self.inline: dict[int, list[str]] = {}  # seq → its images' base64
        self._seqs: dict[str, int] = {}
        self._next = 0

    # --- reading -------------------------------------------------------------------------------------------------

    @property
    def latest_seq(self) -> int:
        return max(self.items, default=0)

    def after(self, seq: int, limit: int) -> list[ConversationItem]:
        newer = [self.items[s] for s in sorted(self.items) if s > seq]
        return newer[-limit:] if seq == 0 else newer[:limit]

    def image(self, seq: int, index: int) -> str | None:
        found = self.inline.get(seq, [])
        return found[index] if 0 <= index < len(found) else None

    # --- building ------------------------------------------------------------------------------------------------

    def _seq(self, key: str) -> int:
        if key not in self._seqs:
            self._next += 1
            self._seqs[key] = self._next
        return self._seqs[key]

    def _put(self, item: ConversationItem) -> ConversationItem:
        self.items[item.seq] = item
        for seq in sorted(self.items)[:-MAX_ITEMS]:
            del self.items[seq]
            self.inline.pop(seq, None)
        return item

    def load(self, messages: Any) -> list[ConversationItem]:
        """`GET /session/{id}/message`'s answer: each `{info, parts}`, oldest first."""
        made: list[ConversationItem] = []
        for message in messages if isinstance(messages, list) else []:
            info = _obj(_obj(message).get("info"))
            self._role(info)
            for part in _obj(message).get("parts") or []:
                if (item := self.part(_obj(part))) is not None:
                    made.append(item)
            made += self._ended(info)
        return made

    def message(self, info: dict[str, Any]) -> list[ConversationItem]:
        """`message.updated`: its role kept for its parts; an assistant message that ended, its result."""
        self._role(info)
        return self._ended(info)

    def _role(self, info: dict[str, Any]) -> None:
        if isinstance(mid := info.get("id"), str) and isinstance(role := info.get("role"), str):
            self.roles[mid] = role

    def _ended(self, info: dict[str, Any]) -> list[ConversationItem]:
        mid = info.get("id")
        if info.get("role") != "assistant" or not isinstance(mid, str):
            return []
        error = _obj(info.get("error"))
        finish = info.get("finish")
        if not error and (not _obj(info.get("time")).get("completed") or finish in (TOOL_CALLS, None)):
            return []
        name = error.get("name") if isinstance(error.get("name"), str) else None
        status = ItemStatus.DONE if not error else ItemStatus.ERROR
        item = ConversationItem(seq=self._seq(f"end:{mid}"), kind=ConversationItemKind.RESULT, text=name, status=status)
        return [self._put(item)]

    def part(self, part: dict[str, Any]) -> ConversationItem | None:
        """`message.part.updated` (or a part read whole): its item, None when it shows nothing."""
        if not isinstance(pid := part.get("id"), str):
            return None
        self.parts[pid] = part
        return self._item(pid, part)

    def delta(self, properties: dict[str, Any]) -> ConversationItem | None:
        """`message.part.delta`: more of a part's text, as it streams."""
        part = self.parts.get(str(properties.get("partID")))
        field, more = properties.get("field", "text"), properties.get("delta")
        if part is None or not isinstance(field, str) or not isinstance(more, str):
            return None
        part[field] = str(part.get(field) or "") + more
        return self._item(str(part["id"]), part)

    def _item(self, pid: str, part: dict[str, Any]) -> ConversationItem | None:
        kind = part.get("type")
        role = self.roles.get(str(part.get("messageID")), "assistant")
        said = ConversationItemKind.PROMPT if role == "user" else ConversationItemKind.REPLY
        if kind in HIDDEN or not isinstance(kind, str):
            return None
        if kind == "text":
            text = str(part.get("text") or "").strip()
            if not text or (role == "user" and (part.get("synthetic") or part.get("ignored"))):
                return None
            return self._put(ConversationItem(seq=self._seq(pid), kind=said, text=text))
        if kind == "tool":
            state = _obj(part.get("state"))
            title = state.get("title") if isinstance(state.get("title"), str) else None
            what = truncate(title) if title else _what(state.get("input"))
            status = TOOL_STATUS.get(str(state.get("status")), ItemStatus.RUNNING)
            tool = str(part.get("tool") or "tool")
            item = ConversationItem(seq=self._seq(pid), kind=ConversationItemKind.TOOL, tool_name=tool, text=what,
                                    status=status, description=title)  # fmt: skip
            return self._put(item)
        if kind in ("subtask", "agent"):
            what = next((part[k] for k in ("description", "prompt", "name") if isinstance(part.get(k), str)), None)
            item = ConversationItem(seq=self._seq(pid), kind=ConversationItemKind.TOOL, tool_name="task",
                                    text=truncate(what) if what else None, status=ItemStatus.DONE)  # fmt: skip
            return self._put(item)
        if kind == "file":
            mime, name = str(part.get("mime") or ""), str(part.get("filename") or "file")
            seq = self._seq(pid)
            if mime.startswith("image/") and (data := _image(part.get("url"), mime)) is not None:
                self.inline[seq] = [data]
                media = [MediaRef(source=MediaSource.INLINE, kind=MediaKind.IMAGE, index=0, media_type=mime)]
                return self._put(ConversationItem(seq=seq, kind=said, text=None, media=media))
            return self._put(ConversationItem(seq=seq, kind=said, text=f"file: {truncate(name)}"))
        if kind == "patch":
            files = [f for f in part.get("files") or [] if isinstance(f, str)]
            edited = f"edited {len(files)} file{'s' * (len(files) != 1)}"
            item = ConversationItem(seq=self._seq(pid), kind=ConversationItemKind.TOOL, tool_name="edit",
                                    text=edited, status=ItemStatus.DONE)  # fmt: skip
            return self._put(item)
        if kind == "compaction":
            item = ConversationItem(seq=self._seq(pid), kind=ConversationItemKind.TOOL, tool_name="compaction",
                                    text="the conversation was compacted", status=ItemStatus.DONE)  # fmt: skip
            return self._put(item)
        return None

    # --- the server's requests ---------------------------------------------------------------------------------------

    def prompt(
        self, request_id: str, kind: ConversationItemKind, text: str | None, tool: str | None
    ) -> ConversationItem:
        seq = self._seq(f"request:{request_id}")
        item = ConversationItem(seq=seq, kind=kind, text=text, tool_name=tool, status=ItemStatus.PENDING)
        return self._put(item)

    def resolve(self, request_id: str, status: ItemStatus) -> ConversationItem | None:
        seq = self._seqs.get(f"request:{request_id}")
        item = self.items.get(seq) if seq is not None else None
        if item is None or item.status != ItemStatus.PENDING:
            return None
        return self._put(item.model_copy(update={"status": status}))
