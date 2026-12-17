"""The conversation of a tmux session's agent, read from its transcript file.

Claude Code writes every event of a session to `~/.claude/projects/<folder>/<session>.jsonl`, one JSON
object per line, in the same shape as Remote Control's event log, so the same builder turns it into
conversation items. This is where the history of a full-screen Claude Code lives: it draws on the
terminal's alternate screen, so tmux keeps no scrollback. Codex writes rollout files
(`agents/codex/rollout.py`); which format a file is in, its session's runtime says (`transcript_formats.py`:
each method takes that format's key; none, from an old record, and the file's name says).

A transcript is read once when its conversation is first asked for (its last part, enough for
FIRST_ITEMS items), then followed: `poll` reads what was appended and returns the new items. Subagent
(sidechain) and meta lines are not the conversation.
"""

import asyncio
import json
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import quote

from muxtower.claude_conversation import SLOTS, ConversationBuilder, RawEvent
from muxtower.errors import NotFound
from muxtower.infra.bus import EventBus
from muxtower.sessions.file_reading import item_linked_files
from muxtower.sessions.inline import Inline
from muxtower.sessions.models import Conversation, ConversationItem, ConversationNews, MediaSource
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS, kind_of

logger = logging.getLogger("muxtower.transcripts")
WARN_EVERY = 3600.0  # seconds: a transcript that stays unreadable is told of once an hour, not each read

# A first read takes the end of the transcript, growing until it holds enough of the conversation
# (tool output and images make some transcripts tens of megabytes).
TAILS = (4_000_000, 16_000_000, 64_000_000)
FIRST_ITEMS = 150
POLL_SECONDS = 1.5
KINDS = {"user", "assistant"}


INLINE_BATCH = 50  # lines read at a time looking for a tool's result
INLINE_LINES = 5000  # how far after its call a tool's result is looked for
WINDOW_BEFORE = 40  # lines read before a searched-for item: the tool calls it answers, if any


class TranscriptFormat(Protocol):
    """Lines of one kind of transcript → conversation items."""

    items: dict[int, ConversationItem]
    _seq: int  # the last line read: set before feeding lines from the middle of a file
    inline_for: int | None  # the item whose result's images are kept (`sessions/inline.py`)
    inline_found: list[Inline] | None

    def feed_lines(self, lines: list[bytes]) -> list[ConversationItem]: ...
    def after(self, seq: int, limit: int) -> list[ConversationItem]: ...


ANTIGRAVITY_TRANSCRIPTS = frozenset({"transcript.jsonl", "transcript_full.jsonl"})


def is_item_transcript(path: str) -> bool:
    """Transcript formats parsed whole into ConversationItems (Codex rollouts, Antigravity transcripts)."""
    name = os.path.basename(path)
    return name.startswith("rollout-") or name in ANTIGRAVITY_TRANSCRIPTS


def thread_of(path: str) -> str:
    """A stable conversation key even for agents that reuse the same file name in each folder."""
    for kind in TRANSCRIPT_FORMATS.values():
        if kind.thread and (thread := kind.thread(path)):
            return thread
    return os.path.splitext(os.path.basename(path))[0]


def builder_for(path: str, key: str | None = None) -> TranscriptFormat:
    """A builder for the transcript's format: the one `key` names (its runtime's), else its file's name."""
    return kind_of(key, path).builder()


@dataclass
class _Followed:
    path: str
    key: str | None  # its format (`transcript_formats.py`), as its session's runtime names it
    offset: int = 0
    partial: bytes = b""
    warned: float = -WARN_EVERY  # monotonic: when it was last told it could not be read
    builder: TranscriptFormat = field(init=False)

    def __post_init__(self) -> None:
        self.builder = builder_for(self.path, self.key)


def _queued(payload: dict[str, Any]) -> dict[str, Any] | None:
    """A message typed while Claude Code worked, that it took in mid-turn (with a tool's result): recorded
    only as a `queued_command` attachment, not as a user message. As the user message it is."""
    attachment = payload.get("attachment")
    if not isinstance(attachment, dict) or attachment.get("type") != "queued_command":
        return None
    if attachment.get("commandMode") not in (None, "prompt") or not attachment.get("prompt"):
        return None
    return {
        "type": "user",
        "uuid": payload.get("uuid"),
        "timestamp": payload.get("timestamp") or attachment.get("timestamp"),
        "message": {"role": "user", "content": attachment["prompt"]},
    }


def _event(line: bytes, seq: int) -> RawEvent | None:
    try:
        payload: Any = json.loads(line)
    except ValueError:
        return None
    if isinstance(payload, dict) and payload.get("type") == "attachment":
        payload = _queued(payload)
    if not isinstance(payload, dict) or payload.get("type") not in KINDS:
        return None
    if payload.get("isSidechain") or payload.get("isMeta") or payload.get("isCompactSummary"):
        return None
    # Claude Code writes every line itself, a message only once it takes it in (one still queued is a
    # `queue-operation`): never a controller's message it may not have taken in yet.
    return RawEvent(seq=seq, created_at=payload.get("timestamp"), source="worker", payload=payload)


class ClaudeTranscript(ConversationBuilder):
    """Claude Code's transcript lines, as events of its Remote Control log (one per line)."""

    def __init__(self) -> None:
        super().__init__()
        self._seq = 0

    def feed_lines(self, lines: list[bytes]) -> list[ConversationItem]:
        events = []
        for line in lines:
            self._seq += 1
            if event := _event(line, self._seq):
                events.append(event)
        return self.feed(events)


class Transcripts:
    def __init__(self) -> None:
        self._followed: dict[str, _Followed] = {}
        self._lock = threading.Lock()

    def _read(self, followed: _Followed) -> list[ConversationItem]:
        """Blocking: the lines appended since the last read, into the builder; returns new items."""
        try:
            size = os.path.getsize(followed.path)
            if size < followed.offset:  # rewritten: start over
                followed.offset, followed.partial, followed.builder = 0, b"", builder_for(followed.path, followed.key)
            if size == followed.offset:
                return []
            if followed.offset == 0:
                return self._first(followed, size)
            with open(followed.path, "rb") as f:
                f.seek(followed.offset)
                chunk = followed.partial + f.read()
                followed.offset = f.tell()
        except OSError as exc:
            now = time.monotonic()
            if now - followed.warned >= WARN_EVERY:
                followed.warned = now
                logger.warning("cannot read transcript %s (said again in an hour if still so): %s", followed.path, exc)
            return []
        return self._feed(followed, chunk)

    def _first(self, followed: _Followed, size: int) -> list[ConversationItem]:
        # A tail can start after the metadata that identifies a helper.
        kind = kind_of(followed.key, followed.path)
        if kind.parent and kind.parent(followed.path) is not None:
            return []  # stay at offset zero so later appends are checked too
        for tail in (*TAILS, size):
            followed.builder = builder_for(followed.path, followed.key)
            with open(followed.path, "rb") as f:
                if size > tail:
                    f.seek(size - tail)
                    f.readline()  # skip the cut line
                chunk = f.read()
                followed.offset = f.tell()
            items = self._feed(followed, chunk)
            if len(followed.builder.items) >= FIRST_ITEMS or size <= tail:
                return items
        return items

    def _feed(self, followed: _Followed, chunk: bytes) -> list[ConversationItem]:
        *lines, followed.partial = chunk.split(b"\n")
        return followed.builder.feed_lines(lines)

    def conversation(self, session_id: str, path: str, after: int, limit: int, key: str | None) -> Conversation:
        """`key`: the transcript's format, as its session's runtime names it (`transcript_formats.py`)."""
        kind = kind_of(key, path)
        if kind.store is not None:  # kept in its agent's own store: read whole
            stored = kind.store(path)
            items = stored.after(after, limit)
            return Conversation(session_id=session_id, items=items, latest_seq=stored.latest_seq,
                                thread=kind.agent_id(path))  # fmt: skip
        with self._lock:
            followed = self._followed.get(session_id)
            if followed is None or followed.path != path:  # a new Claude Code session (/clear, resume)
                followed = self._followed[session_id] = _Followed(path, key)
            self._read(followed)
            items = followed.builder.after(after, limit)
            latest = max(followed.builder.items, default=0)
        return Conversation(session_id=session_id, items=items, latest_seq=latest, thread=thread_of(path))

    def window(self, session_id: str, path: str, seq: int, limit: int, key: str | None) -> Conversation:
        """The items from `seq` on, read from the transcript where they are (a search led there, further
        back than the latest kept): where its format's seq says its line (`by_line`), only a few lines before
        it and `limit` after are read; another is read on from its start."""
        kind = kind_of(key, path)
        if kind.store is not None:
            return Conversation(session_id=session_id, items=kind.store(path).after(seq - 1, limit), latest_seq=0)
        if not kind.by_line:
            builder = kind.builder()
            with open(path, "rb") as f:
                builder.feed_lines(f.read().splitlines())
            return Conversation(session_id=session_id, items=builder.after(seq - 1, limit), latest_seq=0)
        line = max(1, seq // SLOTS)
        start = max(1, line - WINDOW_BEFORE)
        lines: list[bytes] = []
        with open(path, "rb") as f:
            for n, raw in enumerate(f, 1):
                if n >= start:
                    lines.append(raw)
                if n >= line + limit * 2:
                    break
        builder = kind.builder()
        builder._seq = start - 1
        builder.feed_lines(lines)
        return Conversation(session_id=session_id, items=builder.after(seq - 1, limit), latest_seq=0)

    def shows(self, path: str, written: str, key: str | None) -> bool:
        """Blocking: whether an item of the whole transcript shows the file `written` (`ConversationItem.media`), by
        the same rules as the items kept: each line naming it is read as the conversation reads it. For a path named
        further back than the items kept in memory (MAX_ITEMS)."""
        needles = {written.encode(), json.dumps(written)[1:-1].encode()}
        try:
            with open(path, "rb") as f:
                for n, raw in enumerate(f, 1):
                    if not any(needle in raw for needle in needles):
                        continue
                    builder = builder_for(path, key)
                    builder._seq = n - 1
                    items = builder.feed_lines([raw])
                    if any(m.source == MediaSource.FILE and m.path == written for i in items for m in i.media):
                        return True
        except OSError:
            return False
        return False

    def links(self, path: str, target: str, key: str | None = None) -> bool:
        """Blocking: whether an item of the whole transcript links the local file `target` (`sessions/files.py`),
        by the same rules as the items kept. For a file linked further back than the items kept in memory."""
        base = os.path.basename(target.rstrip("/")) or target
        encoded = quote(base, safe="")
        needles = {
            base.encode(),
            json.dumps(base)[1:-1].encode(),
            encoded.encode(),
            json.dumps(encoded)[1:-1].encode(),
        }
        try:
            with open(path, "rb") as f:
                for n, raw in enumerate(f, 1):
                    if not any(needle in raw for needle in needles):
                        continue
                    builder = builder_for(path, key)
                    builder._seq = n - 1
                    items = builder.feed_lines([raw])
                    if any(target in item_linked_files(item) for item in items):
                        return True
        except OSError:
            return False
        return False

    def inline(self, path: str, seq: int, index: int, key: str | None = None) -> str:
        """Blocking: the base64 of the `index`th image in the result of the tool call `seq` (`sessions/inline.py`),
        read again from the transcript: from that call's line on, until its result. NotFound when there is none."""
        kind = kind_of(key, path)
        if kind.store is not None:
            if (data := kind.store(path).image(seq, index)) is None:
                raise NotFound("the conversation shows no such image")
            return data
        line = seq // SLOTS if kind.by_line else seq
        builder = kind.builder()
        builder._seq, builder.inline_for = line - 1, seq
        batch: list[bytes] = []
        try:
            with open(path, "rb") as f:
                for n, raw in enumerate(f, 1):
                    if n < line:
                        continue
                    batch.append(raw)
                    if len(batch) >= INLINE_BATCH or n >= line + INLINE_LINES:
                        builder.feed_lines(batch)
                        batch = []
                        if builder.inline_found is not None or n >= line + INLINE_LINES:
                            break
                builder.feed_lines(batch)
        except OSError as exc:
            raise NotFound("the transcript cannot be read") from exc
        found = builder.inline_found or []
        if not 0 <= index < len(found):
            raise NotFound("the conversation shows no such image")
        return found[index][1]

    def poll(self, paths: dict[str, str]) -> dict[str, list[ConversationItem]]:
        """Blocking. New items of the transcripts being followed (`paths`: session id → its transcript now); stops
        following sessions that are gone. One that moved to another transcript (Claude Code's /clear, /compact, a
        resume) is followed there, from its start: its items, with seqs of their own (a line's), are the whole
        conversation now, and the app, given items older than the newest it shows, reads it again in place of all."""
        news: dict[str, list[ConversationItem]] = {}
        with self._lock:
            for session_id in list(self._followed):
                followed, path = self._followed[session_id], paths.get(session_id)
                if path is None:
                    del self._followed[session_id]
                    continue
                moved = path != followed.path
                if moved:
                    followed = self._followed[session_id] = _Followed(path, followed.key)
                if items := self._read(followed):  # the first read of another: its latest, as a first read is
                    news[session_id] = items[-FIRST_ITEMS:] if moved else items
        return news

    async def run_loop(self, bus: EventBus, paths: Callable[[], dict[str, str]]) -> None:
        while True:
            try:
                now = paths()
                for session_id, items in (await asyncio.to_thread(self.poll, now)).items():
                    bus.publish(f"conversation:{session_id}", ConversationNews(items, thread_of(now[session_id])))
            except Exception:
                logger.exception("transcript poll failed")
            await asyncio.sleep(POLL_SECONDS)
