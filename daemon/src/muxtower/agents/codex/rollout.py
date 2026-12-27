"""A Codex session's conversation, read from its rollout file.

Codex writes each session to `~/.codex/sessions/YYYY/MM/DD/rollout-<time>-<thread id>.jsonl`: one
`{timestamp, type, payload}` per line. What the owner and the agent said are `event_msg`s
(`user_message`, `agent_message`); tool calls are `response_item`s (`function_call`, `custom_tool_call`,
`local_shell_call`, `web_search_call`) whose output arrives later under the same `call_id`; a turn ends
with `task_complete` (or `turn_complete`, `turn_aborted`). Approval prompts are never written down, so
the file cannot tell a waiting turn from a working one: the screen does.

In "code mode" a tool call is a script (`custom_tool_call` named `exec`) that calls the real tools, as
`tools.exec_command({cmd: …})` (a JavaScript object: its keys may be bare): the first one it calls names
the call.
"""

import json
import re
from datetime import datetime
from typing import Any

from muxtower.agent_text import describe_tool_input, truncate
from muxtower.agents.codex.metadata import child_of
from muxtower.agents.codex.prompts import Prompts
from muxtower.matching import DOTALL, BoundedPattern
from muxtower.sessions.inline import inline_images
from muxtower.sessions.inline_identity import LocatedImages
from muxtower.sessions.models import ConversationItem, ConversationItemKind, ItemStatus
from muxtower.shared.items import as_shared

MAX_ITEMS = 2000
TOOL_CALLS = {"function_call", "custom_tool_call", "local_shell_call", "web_search_call"}
TOOL_OUTPUTS = {"function_call_output", "custom_tool_call_output", "local_shell_call_output"}
TURN_STARTS = {"task_started", "turn_started"}
TURN_ENDS = {"task_complete", "turn_complete"}
ABORTED = {"turn_aborted", "task_aborted"}
SCRIPT_CALL = BoundedPattern(r'tools\.(\w+)\(\s*(\{.*?\}|"(?:[^"\\]|\\.)*")\s*\)', DOTALL)
PATCHED_FILE = re.compile(r"\*\*\* (?:Add|Update|Delete) File: (\S+)")
FAILED = re.compile(r'^(Script failed|Process exited with code [1-9])|Exit code: [1-9]|"exit_code":\s*[1-9]', re.M)
BARE_KEY = re.compile(r"[A-Za-z_$][\w$]*")


def _at(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None


def _json(text: Any) -> Any:
    try:
        return json.loads(text) if isinstance(text, str) else text
    except ValueError:
        return None


def _script_object(text: str) -> Any:
    """The argument of a code-mode call: JSON, or a JavaScript object literal whose keys are bare words and
    whose strings may be single-quoted."""
    if (found := _json(text)) is not None:
        return found
    out: list[str] = []
    last = ""  # the last character that is not a space: a bare word is a key only after "{" or ","
    i = 0
    while i < len(text):
        c = text[i]
        if c in "\"'":
            end = i + 1
            while end < len(text) and text[end] != c:
                end += 2 if text[end] == "\\" else 1
            inner = text[i + 1 : end]
            if c == "'":
                inner = re.sub(r'(?<!\\)"', '\\"', inner.replace("\\'", "'"))
            out.append(f'"{inner}"')
            last, i = '"', end + 1
        elif (word := BARE_KEY.match(text, i)) and last in ("{", ","):
            out.append(f'"{word.group()}"' if text[word.end() :].lstrip().startswith(":") else word.group())
            last, i = word.group()[-1], word.end()
        else:
            out.append(c)
            last = c if not c.isspace() else last
            i += 1
    return _json("".join(out))


def _output_text(output: Any) -> str:
    if isinstance(output, list):
        return "\n".join(str(o.get("text") or "") for o in output if isinstance(o, dict))
    return str(output or "")


def _reasoning_text(*fields: Any) -> str:
    """Extracts human-readable reasoning text from Codex summary/content fields (strings or text blocks)."""
    for field in fields:
        if isinstance(field, str) and (text := field.strip()):
            return text
        if isinstance(field, list):
            parts = [
                str(part.get("text") or "").strip() if isinstance(part, dict) else str(part).strip()
                for part in field
                if isinstance(part, str | dict)
            ]
            if text := "\n\n".join(p for p in parts if p):
                return text
    return ""


def tool_of(payload: dict[str, Any]) -> tuple[str, str | None]:
    """The tool a call runs and the one line that says what it does."""
    kind = payload.get("type")
    if kind == "local_shell_call":
        command = (payload.get("action") or {}).get("command")
        return "exec_command", " ".join(command) if isinstance(command, list) else None
    if kind == "web_search_call":
        query = (payload.get("action") or {}).get("query")
        return "web_search", str(query) if query else None
    name = str(payload.get("name") or "tool")
    if kind == "custom_tool_call" and name == "exec":  # code mode: a script calling tools
        script = str(payload.get("input") or "")
        found = SCRIPT_CALL.search(script)
        if found:
            args = _script_object(found.group(2))
            if isinstance(args, str) and (patched := PATCHED_FILE.search(args)):  # apply_patch("*** Begin Patch…")
                return found.group(1), patched.group(1)
            return found.group(1), describe_tool_input(args) if isinstance(args, dict) else truncate(found.group(2))
        return "exec", truncate(script) or None
    args = _json(payload.get("arguments")) if kind == "function_call" else payload.get("input")
    if isinstance(args, dict):
        return name, describe_tool_input(args)
    return name, truncate(str(args)) if args else None


class RolloutBuilder(LocatedImages):
    """Rollout lines → conversation items, in the order written; a tool call's item is sent again once
    its output tells how it ended."""

    def __init__(self) -> None:
        super().__init__()
        self.items: dict[int, ConversationItem] = {}
        self._calls: dict[str, int] = {}  # call_id → its item's seq
        self._seq = 0
        self._pending_thinking: list[str] = []
        self._woken = False  # a turn started, and neither a prompt nor anything the agent did has come yet
        self._child: bool | None = None  # until its first session_meta says
        self._prompts = Prompts()

    def _note_thinking(self, text: str) -> list[ConversationItem]:
        """Buffers reasoning to attach to the next reply or tool call (suppressing consecutive duplicates)."""
        if text and (not self._pending_thinking or self._pending_thinking[-1] != text):
            self._pending_thinking.append(text)
        return []

    def _take_woken(self) -> bool:
        """Whether this is the first of a turn no prompt started (Codex going on with its goal by itself)."""
        woken, self._woken = self._woken, False
        return woken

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
            offset = self.byte_offset
            if offset is not None:
                self.byte_offset = offset + len(line) + 1
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and isinstance(record.get("payload"), dict):
                sub = record["payload"].get("type")
                if offset is not None and sub == "item_completed":
                    self.remember(self._seq, offset, line)
                for item in self._apply(str(record.get("type")), record["payload"], _at(record.get("timestamp"))):
                    if offset is not None and item.seq == self._seq and item.kind == ConversationItemKind.TOOL:
                        self.remember(item.seq, offset, line)
                    self.items[item.seq] = item
                    touched[item.seq] = item
                if sub == "item_completed":
                    self.origins.pop(self._seq, None)
        for seq in sorted(self.items)[:-MAX_ITEMS]:
            del self.items[seq]
            self.origins.pop(seq, None)
        return [touched[s] for s in sorted(touched)]

    def _item(self, kind: ConversationItemKind, at: datetime | None, **fields: Any) -> ConversationItem:
        return ConversationItem(seq=self._seq, at=at, kind=kind, **fields)

    def _finish(self, call_id: Any, status: ItemStatus) -> list[ConversationItem]:
        seq = self._calls.get(str(call_id))
        item = self.items.get(seq) if seq is not None else None
        if item is None or item.status == ItemStatus.ERROR:
            return []
        return [item.model_copy(update={"status": status})]

    def _item_completed(self, item: dict[str, Any], at: datetime | None) -> list[ConversationItem]:
        """What the owner and the agent said, as Codex 0.164 and later write it."""
        kind = item.get("type")
        if kind == "UserMessage":
            self._pending_thinking.clear()
            self._woken = False
            content = item.get("content")
            images = inline_images(content)
            prompt = self._prompts.item(self._seq, content, inline=bool(images))
            prompt.at = at
            return [self._inline(prompt, self._seq, images) or prompt]
        elif kind == "Reasoning":
            return self._note_thinking(
                _reasoning_text(
                    item.get("summary_text"), item.get("summary"), item.get("raw_content"), item.get("content")
                )
            )
        elif kind in ("AgentMessage", "Plan"):
            parts = item.get("content") if kind == "AgentMessage" else [{"text": item.get("text")}]
            texts = [str(c.get("text") or "") for c in parts or [] if isinstance(c, dict)]
            if text := "\n".join(t for t in texts if t.strip()).strip():
                thinking, woken = self._take_thinking(), self._take_woken()
                return [self._item(ConversationItemKind.REPLY, at, text=text, thinking=thinking, woken=woken)]
        return []

    def _apply(self, kind: str, payload: dict[str, Any], at: datetime | None) -> list[ConversationItem]:
        sub = payload.get("type")
        if kind == "session_meta" and self._child is None:
            # Only the first one is this thread's: a helper's rollout can copy its parent's after it.
            self._child = child_of(payload) is not None
        if self._child:
            return []
        if kind == "event_msg":
            if sub in TURN_STARTS:
                self._woken = True
                return []
            if sub == "user_message":
                self._pending_thinking.clear()
                self._woken = False
                content: list[dict[str, Any]] = [{"type": "text", "text": payload.get("message")}]
                local = payload.get("local_images")
                if isinstance(local, list):
                    content.extend({"type": "local_image", "path": path} for path in local)
                inlines = inline_images(payload.get("images"))
                prompt = self._prompts.item(self._seq, content, inline=bool(inlines))
                prompt.at = at
                return [self._inline(prompt, self._seq, inlines) or prompt]
            if sub == "agent_message" and (text := str(payload.get("message") or "").strip()):
                thinking, woken = self._take_thinking(), self._take_woken()
                return [self._item(ConversationItemKind.REPLY, at, text=text, thinking=thinking, woken=woken)]
            if sub == "agent_reasoning":
                return self._note_thinking(_reasoning_text(payload.get("text")))
            if sub == "item_completed" and isinstance(payload.get("item"), dict):
                return self._item_completed(payload["item"], at)
            if sub == "exec_command_end" and payload.get("exit_code") not in (0, None):
                return self._finish(payload.get("call_id"), ItemStatus.ERROR)
            if sub in TURN_ENDS:
                self._pending_thinking.clear()
                return [self._item(ConversationItemKind.RESULT, at, status=ItemStatus.DONE)]
            if sub in ABORTED:
                self._pending_thinking.clear()
                reason = str(payload.get("reason") or "interrupted")
                return [self._item(ConversationItemKind.RESULT, at, text=reason, status=ItemStatus.ERROR)]
            if sub == "error" and (text := str(payload.get("message") or "").strip()):
                return [self._item(ConversationItemKind.RESULT, at, text=text, status=ItemStatus.ERROR)]
            return []
        if kind != "response_item":
            return []
        if sub == "reasoning":
            return self._note_thinking(_reasoning_text(payload.get("summary"), payload.get("content")))
        if sub in TOOL_CALLS:
            name, what = tool_of(payload)
            done = sub == "web_search_call" or payload.get("status") == "failed"
            status = (
                ItemStatus.ERROR
                if payload.get("status") == "failed"
                else ItemStatus.DONE
                if done
                else ItemStatus.RUNNING
            )
            if call_id := payload.get("call_id"):
                self._calls[str(call_id)] = self._seq
            return [
                self._item(
                    ConversationItemKind.TOOL,
                    at,
                    tool_name=name,
                    text=what,
                    thinking=self._take_thinking(),
                    woken=self._take_woken(),
                    status=status,
                )
            ]
        if sub in TOOL_OUTPUTS:
            output = _output_text(payload.get("output"))
            seq = self._calls.get(str(payload.get("call_id")))
            if seq is not None and (call := self.items.get(seq)) and (shared := as_shared(call, output)):
                return [shared]
            failed = FAILED.search(output)
            finished = self._finish(payload.get("call_id"), ItemStatus.ERROR if failed else ItemStatus.DONE)
            images = inline_images(payload.get("output"))
            if seq is None or not images:
                return finished
            item = self._inline(finished[0] if finished else self.items.get(seq), seq, images)
            return [item] if item else []
        return []
