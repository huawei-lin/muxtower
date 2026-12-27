"""Claude Code's event log → conversation items (pure; no I/O). Shared by Remote Control (its event log)
and local transcripts (`~/.claude/projects/…/<session>.jsonl`, the same events, one per line).

Claude Code's stream-json events: `user` (prompts and tool results), `assistant` (prose and tool
calls), `control_request` from the worker (`can_use_tool`: a permission prompt; AskUserQuestion and
ExitPlanMode arrive this way too), `control_response` (any controller's answer) and `result` (turn
end). Everything else (system, progress, rate limits) is not conversation.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from muxtower.agent_text import describe_tool_input, tool_description
from muxtower.claude_next_step import WRAP_UP_TOOLS, next_step
from muxtower.claude_taken_in import Repeated, TakenIn, Waiting
from muxtower.sessions.inline import Finding, inline_images
from muxtower.sessions.models import ConversationItem, ConversationItemKind, ItemStatus
from muxtower.sessions.turn_end import TurnEnd, turn_end
from muxtower.shared.items import as_shared, output_text
from muxtower.slash.syntax import command_word


@dataclass(frozen=True)
class RawEvent:
    """One event of a session's log, unwrapped from its transport (an API envelope, a transcript line)."""

    seq: int
    created_at: str | None
    source: str | None  # "worker" (Claude Code) or "client" (a controller: claude.ai, the apps, us)
    payload: dict[str, Any] = field(default_factory=dict)


# A single event can produce several items (prose + tool calls); item seq = event seq * SLOTS + index.
SLOTS = 16
MAX_ITEMS = 400
# Injected context, not something a person typed.
SYNTHETIC_PREFIXES = (
    "<command-", "<local-command", "<bash-stdout", "<bash-stderr", "<system-reminder", "<task-notification", "Caveat:"
)  # fmt: skip
# What starts a turn with no prompt: a background task's or a monitor's notice, a scheduled wake-up (a transcript's
# `turnOrigin`; an older line, and Remote Control's log, by the notice's own `origin` or opening).
WAKES = frozenset({"task_notification", "scheduled"})
NOTICE = "<task-notification"
# A slash command as typed (`/loop 5m check the build`). What it expands to (a skill's prompt) comes in
# the next event, marked `isSynthetic` (`isMeta` in a transcript), and is not shown.
COMMAND = re.compile(r"<command-name>\s*([^\s<]+)\s*</command-name>")
# Claude Code's own commands (`/compact`, `/clear`, `/model`, a `!` shell line) ask the model nothing: their turn ends
# with no reply by design. Told by what Claude Code writes: the command as typed (`<command-name>`), its output (a user
# message, or a `local_command` system event, that starts with one of LOCAL_OUTPUT), a compaction the owner asked for
# (a `compact_boundary` not marked `auto`). Only a message a controller sent, of which Claude Code wrote nothing (yet),
# is taken for one by its words (`slash/syntax.py`: one word after the slash, never a path).
LOCAL_OUTPUT = ("<local-command-stdout", "<local-command-stderr", "<bash-stdout", "<bash-stderr")
# A `!` line run in Claude Code's shell mode, as it records it: shown as typed.
BASH_INPUT = re.compile(r"<bash-input>(.*?)</bash-input>", re.DOTALL)
# Claude Code records pasted text wrapped as `<pasted_content id="…">…</pasted_content id="…">`: shown as typed.
PASTED = re.compile(r"\n?</?pasted_content\b[^<>]*>\n?")
QUESTION_TOOLS = {"AskUserQuestion"}
UNLISTED_TOOLS = {"AskUserQuestion", "ExitPlanMode", *WRAP_UP_TOOLS}  # shown as their prompt, not as a tool call


@dataclass
class PendingRequest:
    request_id: str
    tool_name: str
    tool_input: dict[str, Any]
    tool_use_id: str | None
    item_seq: int

    @property
    def is_question(self) -> bool:
        return self.tool_name in QUESTION_TOOLS

    @property
    def question(self) -> dict[str, Any]:
        """The first question of an AskUserQuestion prompt; muxtower offers and answers that one."""
        questions = self.tool_input.get("questions") or []
        first = questions[0] if questions else None
        return first if isinstance(first, dict) else {}


def _at(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _typed(text: str) -> str | None:
    """A prompt as the person typed it: its text, a slash command as `/name args`, nothing if injected."""
    if command := COMMAND.search(text):
        name = command[1] if command[1].startswith("/") else f"/{command[1]}"
        _, _, after = text[command.end() :].partition("<command-args>")
        args, closed, _ = after.partition("</command-args>")
        return f"{name} {args.strip() if closed else ''}".strip()
    if text.startswith(SYNTHETIC_PREFIXES):
        return None
    if text.startswith("<bash-input>") and (line := BASH_INPUT.match(text)):
        return f"!{line[1]}"
    return PASTED.sub("\n", text).strip() if "<pasted_content" in text else text


def _blocks(payload: dict[str, Any]) -> list[dict[str, Any]]:
    content = (payload.get("message") or {}).get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content or [] if isinstance(b, dict)]


def wakes(payload: dict[str, Any]) -> bool:
    """Whether this user message is no one's: what woke the agent up by itself (`WAKES`)."""
    if payload.get("turnOrigin") in WAKES:
        return True
    origin = payload.get("origin")
    if isinstance(origin, dict) and origin.get("kind") == "task-notification":
        return True
    texts = [str(b.get("text") or "").strip() for b in _blocks(payload) if b.get("type") == "text"]
    return bool(texts) and all(t.startswith(NOTICE) for t in texts)


# What the agent itself writes in a conversation, as against the owner's prompts.
AGENT_KINDS = frozenset(
    {
        ConversationItemKind.REPLY,
        ConversationItemKind.TOOL,
        ConversationItemKind.APPROVAL,
        ConversationItemKind.QUESTION,
        ConversationItemKind.RESULT,
        ConversationItemKind.NEXT_STEP,
        ConversationItemKind.SHARED,
    }
)


_TASK_DONE = frozenset({"completed", "stopped", "failed", "cancelled", "canceled", "killed", "done", "error"})
_MAX_BACKGROUND_TASKS = 8


def _task_label(task: Any) -> str | None:
    if isinstance(task, str):
        text = " ".join(task.split())
        return text[:120] if text else None
    if isinstance(task, dict):
        for key in ("description", "summary", "command", "title", "name", "task_type", "type", "task_id", "id"):
            val = task.get(key)
            if isinstance(val, str) and (text := " ".join(val.split())):
                return text[:120]
    return None


@dataclass
class ConversationBuilder(Finding):
    items: dict[int, ConversationItem] = field(default_factory=dict)
    latest_event_seq: int = 0
    _tools: dict[str, int] = field(default_factory=dict)  # tool_use_id -> item seq
    _requests: dict[str, PendingRequest] = field(default_factory=dict)  # unresolved prompts
    _next_steps: list[int] = field(default_factory=list)  # next_step items nobody has answered yet
    _taken_in: TakenIn = field(default_factory=TakenIn)  # which controllers' messages went in
    _images: dict[int, int] = field(default_factory=dict)  # prompt item seq -> pictures sent with it
    _local: set[int] = field(default_factory=set)  # prompts (item seq) that ran a local command: no reply asked
    _last_prompt: int | None = None  # the newest prompt's item seq, while no turn ended since
    _turn_end: tuple[int, TurnEnd | None] | None = None  # (latest_event_seq it was read at, what it said)
    _background_tasks: dict[str, str] = field(default_factory=dict)  # running background task id -> label

    _woken: bool = False  # a turn no prompt started has begun, and nothing it said or did has come yet
    _pending_thinking: list[str] = field(default_factory=list)  # buffered thinking-only assistant events

    def _note_thinking(self, text: str | None) -> None:
        if text and (not self._pending_thinking or self._pending_thinking[-1] != text):
            self._pending_thinking.append(text)

    def _take_thinking(self) -> str | None:
        if not self._pending_thinking:
            return None
        joined = "\n\n".join(self._pending_thinking)
        self._pending_thinking.clear()
        return joined

    def _take_woken(self) -> bool:
        woken, self._woken = self._woken, False
        return woken

    def _went_in(self, taken: list[Waiting]) -> list[ConversationItem]:
        """These prompts went in: no longer pending."""
        items = [self.items.get(w.item_seq) for w in taken]
        return [i.model_copy(update={"status": None}) for i in items if i is not None]

    @property
    def pending(self) -> PendingRequest | None:
        """The newest prompt nobody has answered yet."""
        return max(self._requests.values(), key=lambda r: r.item_seq, default=None)

    @property
    def turn_end(self) -> TurnEnd | None:
        """How the last turn ended (`turn_end`), read again only after new events: asked at every listing."""
        if self._turn_end is None or self._turn_end[0] != self.latest_event_seq:
            self._turn_end = (self.latest_event_seq, turn_end(self.items, self._images, self._local))
        return self._turn_end[1]

    @property
    def last_reply(self) -> str | None:
        for seq in sorted(self.items, reverse=True):
            if self.items[seq].kind == ConversationItemKind.REPLY:
                return self.items[seq].text
        return None

    @property
    def last_output_at(self) -> datetime | None:
        """When the agent last said or did something (a reply, a tool call, a prompt to the owner, the end
        of a turn): not what the owner sent, and not other events (a connection coming back)."""
        return max((i.at for i in self.items.values() if i.at and i.kind in AGENT_KINDS), default=None)

    @property
    def background_tasks(self) -> list[str]:
        """Currently running background tasks reported by Remote Control system events."""
        seen: set[str] = set()
        out: list[str] = []
        for label in self._background_tasks.values():
            if label not in seen:
                seen.add(label)
                out.append(label)
                if len(out) >= _MAX_BACKGROUND_TASKS:
                    break
        return out

    def _apply_background_task(self, payload: dict[str, Any]) -> None:
        subtype = payload.get("subtype")
        if subtype == "background_tasks_changed":
            raw_tasks = payload.get("tasks")
            if not isinstance(raw_tasks, list):
                return
            updated: dict[str, str] = {}
            for idx, entry in enumerate(raw_tasks):
                if isinstance(entry, dict) and str(entry.get("status") or "").lower() in _TASK_DONE:
                    continue
                key = (
                    str(entry.get("task_id") or entry.get("id") or f"bg-{idx}")
                    if isinstance(entry, dict)
                    else f"bg-{idx}"
                )
                if label := _task_label(entry):
                    updated[key] = label
            self._background_tasks = updated
            return
        task_id = str(payload.get("task_id") or payload.get("id") or "")
        if not task_id:
            return
        if subtype == "task_started":
            if label := _task_label(payload):
                self._background_tasks[task_id] = label
        elif subtype == "task_updated":
            if str(payload.get("status") or "").lower() in _TASK_DONE:
                self._background_tasks.pop(task_id, None)
            elif task_id in self._background_tasks and (label := _task_label(payload)):
                self._background_tasks[task_id] = label
        elif subtype == "task_notification":
            self._background_tasks.pop(task_id, None)

    def after(self, seq: int, limit: int) -> list[ConversationItem]:
        newer = [self.items[s] for s in sorted(self.items) if s > seq]
        return newer[-limit:] if seq == 0 else newer[:limit]

    def feed(self, events: list[RawEvent]) -> list[ConversationItem]:
        """Applies events in order (duplicates ignored); returns the items that are new or changed."""
        touched: dict[int, ConversationItem] = {}
        for event in sorted(events, key=lambda e: e.seq):
            if event.seq <= self.latest_event_seq:
                continue
            self.latest_event_seq = event.seq
            for item in self._apply(event):
                self.items[item.seq] = item
                touched[item.seq] = item
        for seq in sorted(self.items)[:-MAX_ITEMS]:
            del self.items[seq]
            self._images.pop(seq, None)
            self._local.discard(seq)
        return [touched[s] for s in sorted(touched)]

    def _set_status(self, item_seq: int, status: ItemStatus) -> ConversationItem | None:
        item = self.items.get(item_seq)
        if item is None or item.status == status:
            return None
        return item.model_copy(update={"status": status})

    def _local_command(self, payload: dict[str, Any]) -> None:
        """What a message says of the newest prompt, its turn not ended yet: a command's local output (no reply asked
        of the model), or what a command expands into (a skill's prompt, `isSynthetic`/`isMeta`), which asks one."""
        if self._last_prompt is None:
            return
        if payload.get("type") == "system":
            texts = [str(payload.get("content") or "").strip()]
        else:
            texts = [str(b.get("text") or "").strip() for b in _blocks(payload) if b.get("type") == "text"]
        if any(t.startswith(LOCAL_OUTPUT) for t in texts):
            self._local.add(self._last_prompt)
        elif (payload.get("isSynthetic") or payload.get("isMeta")) and any(_typed(t) for t in texts):
            self._local.discard(self._last_prompt)

    def _apply(self, event: RawEvent) -> list[ConversationItem]:
        payload, kind = event.payload, event.payload.get("type")
        base = event.seq * SLOTS
        at = _at(event.created_at)
        out: list[ConversationItem] = []
        if event.source != "client":
            out += self._went_in(self._taken_in.read(payload))

        if kind == "user" and payload.get("isCompactSummary"):
            pass  # the summary a compaction starts the conversation again with: no one typed it
        elif kind == "user" and wakes(payload):
            self._woken = True
        elif kind == "user":
            blocks = _blocks(payload)
            texts = []
            self._local_command(payload)
            commanded = False  # Claude Code wrote it as its own command
            for block in blocks:
                if block.get("type") == "tool_result":
                    seq = self._tools.get(str(block.get("tool_use_id")))
                    called = self.items.get(seq) if seq is not None else None
                    if called is not None and not block.get("is_error"):
                        if shared := as_shared(called, output_text(block.get("content"))):
                            out.append(shared)
                            continue
                    if seq is not None:
                        done = self._set_status(seq, ItemStatus.ERROR if block.get("is_error") else ItemStatus.DONE)
                        images = inline_images(block.get("content"))
                        if done := self._inline(done or (self.items.get(seq) if images else None), seq, images):
                            out.append(done)
                elif block.get("type") == "text" and not (payload.get("isSynthetic") or payload.get("isMeta")):
                    raw = str(block.get("text") or "").strip()
                    commanded = commanded or COMMAND.search(raw) is not None
                    if text := _typed(raw):
                        texts.append(text)
            prompt_images = [] if (payload.get("isSynthetic") or payload.get("isMeta")) else inline_images(blocks)
            text = "\n".join(texts)
            if texts and event.source == "worker":
                copy = Repeated(str(payload.get("uuid")), text, at, by_words=bool(payload.get("origin")))
                if (again := self._taken_in.repeated(copy)) is not None:  # that message: not a second one
                    if commanded:
                        self._local.update(w.item_seq for w in again)
                    self._woken = False
                    return out + self._went_in(again)
            if texts or prompt_images:
                self._pending_thinking.clear()
                uuid = payload.get("uuid")
                held = event.source == "client" and bool(uuid)
                status = ItemStatus.PENDING if held else None
                prompt = ConversationItem(
                    seq=base, at=at, kind=ConversationItemKind.PROMPT, text=text or None, status=status
                )
                prompt = self._inline(prompt, base, prompt_images) or prompt
                out.append(prompt)
                self._last_prompt = base
                self._woken = False
                # Local unless it expands into a prompt (`_local_command`, on the next message).
                if commanded or (event.source == "client" and command_word(text, compat=False) is not None):
                    self._local.add(base)
                if pictures := sum(1 for b in blocks if b.get("type") == "image"):
                    self._images[base] = pictures
                if held:
                    self._taken_in.sent(str(uuid), base, text, at)
                out += [i for s in self._next_steps if (i := self._set_status(s, ItemStatus.ANSWERED))]
                self._next_steps.clear()

        elif kind == "assistant":
            blocks = _blocks(payload)
            thoughts = [str(b.get("thinking") or "") for b in blocks if b.get("type") == "thinking"]
            self._note_thinking("\n\n".join(t.strip() for t in thoughts if t.strip()).strip() or None)
            prose = [str(b.get("text") or "") for b in blocks if b.get("type") == "text"]
            prose_text = "\n".join(p for p in prose if p.strip()).strip()
            index = 0
            if prose_text:
                out.append(
                    ConversationItem(
                        seq=base,
                        at=at,
                        kind=ConversationItemKind.REPLY,
                        text=prose_text,
                        thinking=self._take_thinking(),
                        woken=self._take_woken(),
                    )
                )
                index = 1
            for block in blocks:
                name = str(block.get("name") or "")
                if index < SLOTS and (step := next_step(block, base + index, at)):
                    out.append(step)
                    self._next_steps.append(step.seq)
                    index += 1
                if block.get("type") != "tool_use" or name in UNLISTED_TOOLS or index >= SLOTS:
                    continue
                seq = base + index
                index += 1
                self._tools[str(block.get("id"))] = seq
                out.append(
                    ConversationItem(
                        seq=seq,
                        at=at,
                        kind=ConversationItemKind.TOOL,
                        tool_name=name,
                        text=describe_tool_input(block.get("input")),
                        thinking=self._take_thinking(),
                        woken=self._take_woken(),
                        description=tool_description(block.get("input")),
                        status=ItemStatus.RUNNING,
                    )  # fmt: skip
                )

        elif kind == "control_request" and event.source != "client":
            request = payload.get("request") or {}
            if request.get("subtype") == "can_use_tool":
                tool = str(request.get("tool_name") or "")
                raw_input = request.get("input")
                tool_input: dict[str, Any] = raw_input if isinstance(raw_input, dict) else {}
                pending = PendingRequest(
                    request_id=str(payload.get("request_id")), tool_name=tool, tool_input=tool_input,
                    tool_use_id=request.get("tool_use_id"), item_seq=base,
                )  # fmt: skip
                self._requests[pending.request_id] = pending
                item_kind = ConversationItemKind.QUESTION if pending.is_question else ConversationItemKind.APPROVAL
                out.append(
                    ConversationItem(
                        seq=base,
                        at=at,
                        kind=item_kind,
                        tool_name=tool,
                        text=describe_tool_input(tool_input),
                        status=ItemStatus.PENDING,
                    )  # fmt: skip
                )

        elif kind == "control_response":
            response = payload.get("response") or {}
            request_id = str(response.get("request_id") or payload.get("request_id") or "")
            resolved = self._requests.pop(request_id) if request_id in self._requests else None
            if resolved is not None:
                answer = response.get("response") or {}
                if resolved.is_question:
                    answers = (answer.get("updatedInput") or {}).get("answers")
                    status = ItemStatus.ANSWERED if answers else ItemStatus.DISMISSED
                else:
                    status = ItemStatus.ALLOWED if answer.get("behavior") == "allow" else ItemStatus.DENIED
                if changed := self._set_status(resolved.item_seq, status):
                    out.append(changed)

        elif kind == "control_cancel_request":
            cancel_id = str(payload.get("request_id") or "")
            cancelled = self._requests.pop(cancel_id) if cancel_id in self._requests else None
            if cancelled is not None and (changed := self._set_status(cancelled.item_seq, ItemStatus.CANCELLED)):
                out.append(changed)

        elif kind == "system" and payload.get("subtype") == "compact_boundary":
            metadata = payload.get("compact_metadata") or payload.get("compactMetadata")
            auto = isinstance(metadata, dict) and metadata.get("trigger") == "auto"  # mid-turn, not asked for
            if self._last_prompt is not None and not auto:
                self._local.add(self._last_prompt)

        elif kind == "system" and payload.get("subtype") == "local_command":
            self._local_command(payload)

        elif kind == "system" and payload.get("subtype") in (
            "background_tasks_changed",
            "task_started",
            "task_updated",
            "task_notification",
        ):
            self._apply_background_task(payload)

        elif kind == "result":
            self._last_prompt = None  # its turn ended: what comes later says nothing of it
            ok = payload.get("subtype") == "success" and not payload.get("is_error")
            out.append(
                ConversationItem(
                    seq=base,
                    at=at,
                    kind=ConversationItemKind.RESULT,
                    status=ItemStatus.DONE if ok else ItemStatus.ERROR,
                )
            )

        return out
