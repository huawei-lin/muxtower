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
import sys
import threading
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from muxtower.claude_conversation import ConversationBuilder, RawEvent, wakes
from muxtower.errors import Unavailable
from muxtower.infra.bus import EventBus
from muxtower.sessions.inline import Inline
from muxtower.sessions.inline_identity import FileVersion, LocatedImages
from muxtower.sessions.models import Conversation, ConversationItem, ConversationNews
from muxtower.sessions.stitched import map_live_news, stitched_thread
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS, TranscriptKind, kind_of
from muxtower.sessions.transcript_reads import TAILS as TAILS
from muxtower.sessions.transcript_reads import TranscriptReads, read_before

if TYPE_CHECKING:
    from muxtower.sessions.segments import SessionSegmentStore

logger = logging.getLogger("muxtower.transcripts")
WARN_EVERY = 3600.0  # seconds: a transcript that stays unreadable is told of once an hour, not each read

FIRST_ITEMS = 150
POLL_SECONDS = 0.5  # how often the followed transcripts are looked at
PATHS_SECONDS = 1.5  # how often the sessions are listed, to see which transcript each has now
KINDS = {"user", "assistant"}


class TranscriptFormat(Protocol):
    """Lines of one kind of transcript → conversation items."""

    items: dict[int, ConversationItem]
    _seq: int  # the last line read: set before feeding lines from the middle of a file
    inline_for: int | None  # the item whose result's images are kept (`sessions/inline.py`)
    inline_found: list[Inline] | None

    def feed_lines(self, lines: list[bytes]) -> list[ConversationItem]: ...
    def after(self, seq: int, limit: int) -> list[ConversationItem]: ...


def thread_of(path: str) -> str:
    """A stable conversation key even for agents that reuse the same file name in each folder."""
    for kind in TRANSCRIPT_FORMATS.values():
        if kind.thread and (thread := kind.thread(path)):
            return thread
    return os.path.splitext(os.path.basename(path))[0]


def builder_for(path: str, key: str | None) -> TranscriptFormat:
    """A builder for the transcript's format: the one `key` names (its runtime's), else its file's name."""
    return kind_of(key, path).builder()


@dataclass
class _Followed:
    path: str
    key: str | None  # its format (`transcript_formats.py`), as its session's runtime names it
    offset: int = 0
    partial: bytes = b""
    base_bytes: int = 0  # total bytes of immutable prefix segments preceding the leaf file
    version: FileVersion | None = None
    warned: float = -WARN_EVERY  # monotonic: when it was last told it could not be read
    # Items a request read (`conversation`, `earlier`) before the stream was told of them: `poll` takes them.
    untold: dict[int, ConversationItem] = field(default_factory=dict)
    builder: TranscriptFormat = field(init=False)

    def __post_init__(self) -> None:
        self.builder = builder_for(self.path, self.key)


def _has_complete_line(kind: TranscriptKind, path: str) -> bool:
    """True once the file's first line (metadata header) has been flushed with a trailing LF."""
    with kind.open(path) as f:
        return f.readline(4 * 1024 * 1024).endswith(b"\n")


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
    if payload.get("isSidechain") or payload.get("isCompactSummary"):
        return None
    if payload.get("isMeta") and not (payload["type"] == "user" and wakes(payload)):  # a schedule's is meta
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


def _lines_before(kind: TranscriptKind, segments: list[tuple[str, int, bool]], end: int) -> int:
    """Blocking: the lines ahead of byte `end` of `segments` (path, bytes of it read, is it the leaf) read in turn."""
    lines = 0
    for path, size, _ in segments:
        if end <= 0:
            break
        left = min(end, size)
        with kind.open(path) as f:
            while left > 0 and (chunk := f.read(min(left, 1 << 20))):
                lines += chunk.count(b"\n")
                left -= len(chunk)
        end -= size
    return lines


class Transcripts(TranscriptReads):
    def __init__(self) -> None:
        self._followed: dict[str, _Followed] = {}
        self._suppressing: dict[str, bool] = {}
        self._lock = threading.Lock()
        self.segments: SessionSegmentStore | None = None

    def forget(self, session_id: str) -> None:
        """Drops follower state for `session_id` (e.g. after switching runtimes in place)."""
        with self._lock:
            self._followed.pop(session_id, None)
            self._suppressing.pop(session_id, None)

    def _read(self, followed: _Followed) -> list[ConversationItem]:
        """Blocking: the lines appended since the last read, into the builder; returns new items."""
        try:
            kind = kind_of(followed.key, followed.path)
            if kind.public and not kind.public(followed.path):
                followed.offset, followed.partial, followed.base_bytes = 0, b"", 0
                followed.builder = kind.builder()
                followed.untold.clear()
                return []
            st = kind.stat(followed.path)
            size = st.st_size
            old = followed.version
            followed.version = FileVersion.of(followed.path, st)
            rewritten = (kind.public or kind.located_images) and old and not old.continues(followed.version)
            if rewritten or size < followed.offset:  # rewritten: start over
                followed.offset, followed.partial, followed.base_bytes = 0, b"", 0
                followed.builder = builder_for(followed.path, followed.key)
                followed.untold.clear()
            if size == followed.offset:
                return []
            if followed.offset == 0:
                return self._first(followed, size)
            with kind.open(followed.path) as f:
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
        # A tail can start after the metadata that identifies a helper or a paginated fork base.
        kind = kind_of(followed.key, followed.path)
        if (kind.parent or kind.prefixes) and not _has_complete_line(kind, followed.path):
            return []  # wait until line 1 is complete so metadata is never missed
        if kind.parent and kind.parent(followed.path) is not None:
            return []  # stay at offset zero so later appends are checked too
        prefixes = kind.prefixes(followed.path) if kind.prefixes else []
        segments: list[tuple[str, int, bool]] = [(p, end, False) for p, end in prefixes]
        segments.append((followed.path, size, True))
        base_bytes = sum(end for _, end, is_leaf in segments if not is_leaf)
        total = base_bytes + size
        followed.base_bytes = base_bytes
        for tail in (*TAILS, total):
            followed.builder = builder_for(followed.path, followed.key)
            followed.partial = b""
            first_read: int | None = None
            start = max(0, total - tail)
            pos = 0
            touched: dict[int, ConversationItem] = {}
            for seg_path, seg_end, is_leaf in segments:
                seg_start = pos
                pos += seg_end
                if pos <= start:
                    continue
                read_from = max(0, start - seg_start)
                with kind.open(seg_path) as f:
                    if read_from > 0:
                        f.seek(read_from)
                        f.readline()  # skip the cut line
                    actual_start = f.tell()
                    if first_read is None:
                        # A seq says its line in the whole conversation, however far in this read starts: the
                        # same item then keeps its number when a grown file is read again from its end.
                        first_read = seg_start + actual_start
                        followed.builder._seq = _lines_before(kind, segments, first_read)
                    remaining = seg_end - actual_start if not is_leaf else None
                    if remaining is not None and remaining <= 0:
                        continue
                    chunk = f.read(remaining) if remaining is not None else f.read()
                    if is_leaf:
                        followed.offset = f.tell()
                if is_leaf:
                    *lines, followed.partial = chunk.split(b"\n")
                else:
                    *lines, _ = chunk.split(b"\n")
                if isinstance(followed.builder, LocatedImages):
                    followed.builder.byte_offset = seg_start + actual_start
                for item in followed.builder.feed_lines(lines):
                    touched[item.seq] = item
            items = [touched[s] for s in sorted(touched)]
            if len(followed.builder.items) >= FIRST_ITEMS or total <= tail:
                return items
        return items

    def _feed(self, followed: _Followed, chunk: bytes) -> list[ConversationItem]:
        *lines, followed.partial = chunk.split(b"\n")
        if isinstance(followed.builder, LocatedImages):
            followed.builder.byte_offset = followed.base_bytes + followed.offset - len(chunk)
        return followed.builder.feed_lines(lines)

    def _follow(self, session_id: str, path: str, key: str | None) -> _Followed:
        """The session's follower, read up to now for a request (under the lock). The one follower serves the
        stream too, so what this read finds is kept for `poll` to tell; only the read that starts following tells
        nothing, its caller being the first to look. A move to another transcript (/clear) is news as well."""
        followed = self._followed.get(session_id)
        if followed is not None and followed.path == path and followed.key == key:
            items = self._read(followed)  # first: a rewritten file drops what was kept of the old one
            followed.untold.update((item.seq, item) for item in items)
            return followed
        moved = followed is not None
        followed = self._followed[session_id] = _Followed(path, key)
        items = self._read(followed)
        if moved:
            self._suppressing.pop(session_id, None)
            followed.untold = {item.seq: item for item in items[-FIRST_ITEMS:]}
        return followed

    def conversation(self, session_id: str, path: str, after: int, limit: int, key: str | None) -> Conversation:
        """`key`: the transcript's format, as its session's runtime names it (`transcript_formats.py`)."""
        kind = kind_of(key, path)
        if kind.store is not None:  # kept in its agent's own store: read whole
            stored = kind.store(path)
            items = stored.after(after, limit)
            return Conversation(session_id=session_id, items=items, latest_seq=stored.latest_seq,
                                thread=kind.agent_id(path), numbering="stored")  # fmt: skip
        with self._lock:
            followed = self._follow(session_id, path, key)
            items = followed.builder.after(after, limit)
            latest = max(followed.builder.items, default=0)
        return Conversation(session_id=session_id, items=items, latest_seq=latest, thread=thread_of(path))

    def earlier(self, session_id: str, path: str, before: int, limit: int, key: str | None) -> Conversation:
        """The latest `limit` items before `before`: what the follower's tail does not reach, or has let go of.
        None left: none."""
        kind = kind_of(key, path)
        if kind.store is not None:
            items = [i for i in kind.store(path).after(0, sys.maxsize) if i.seq < before][-limit:]
            return Conversation(session_id=session_id, items=items, latest_seq=0,
                                thread=kind.agent_id(path), numbering="stored")  # fmt: skip
        hidden = (kind.public and not kind.public(path)) or (kind.parent and kind.parent(path) is not None)
        try:
            items = [] if hidden else read_before(kind, path, before, limit)
        except OSError as exc:
            raise Unavailable("its conversation cannot be read") from exc
        return Conversation(session_id=session_id, items=items, latest_seq=0, thread=thread_of(path))

    def poll(self, paths: dict[str, str], ids: Collection[str] | None = None) -> dict[str, list[ConversationItem]]:
        """Blocking. New items of the transcripts being followed (`paths`: session id → its transcript now); stops
        following sessions that are gone. `ids`: those followed when `paths` was asked for, the only ones it can
        say are gone. One that moved to another transcript (Claude Code's /clear, /compact, a
        resume) is followed there, from its start: its items, with seqs of their own (a line's), are the whole
        conversation now, and the app, given items older than the newest it shows, reads it again in place of all."""
        news: dict[str, list[ConversationItem]] = {}
        with self._lock:
            for session_id in list(self._followed):
                if ids is not None and session_id not in ids:
                    continue
                followed, path = self._followed[session_id], paths.get(session_id)
                if path is None:
                    del self._followed[session_id]
                    self._suppressing.pop(session_id, None)
                    continue
                moved = path != followed.path
                if moved:
                    followed = self._followed[session_id] = _Followed(path, followed.key)
                    self._suppressing.pop(session_id, None)
                items = self._read(followed)
                if moved:  # the first read of another: its latest, as a first read is
                    items = items[-FIRST_ITEMS:]
                if followed.untold:  # read for a request since the last poll; a newer read of an item wins
                    owed, followed.untold = followed.untold, {}
                    owed.update((item.seq, item) for item in items)
                    items = [owed[seq] for seq in sorted(owed)]
                if items:
                    news[session_id] = items
        return news

    async def run_loop(self, bus: EventBus, paths: Callable[[], dict[str, str]]) -> None:
        known: dict[str, str] = {}
        asked = float("-inf")
        while True:
            try:
                following = {session_id: f.path for session_id, f in list(self._followed.items())}
                now = time.monotonic()
                # Listing the sessions costs more than looking at their files: asked again when due, or at once
                # when a follower is not where the last answer had it.
                if following and (
                    now - asked >= PATHS_SECONDS or any(known.get(s) != path for s, path in following.items())
                ):
                    known, asked = paths(), now
                news = await asyncio.to_thread(self.poll, known, following) if following else {}
                for session_id, items in news.items():
                    active = self.segments.active(session_id) if self.segments is not None else None
                    if active is not None and active.segment_index > 0:
                        mapped, suppressing = map_live_news(
                            active, items, suppress_until_prompt=self._suppressing.get(session_id, False)
                        )
                        self._suppressing[session_id] = suppressing
                        if mapped:
                            bus.publish(
                                f"conversation:{session_id}", ConversationNews(mapped, stitched_thread(session_id))
                            )
                    else:
                        bus.publish(f"conversation:{session_id}", ConversationNews(items, thread_of(known[session_id])))
            except Exception:
                logger.exception("transcript poll failed")
            await asyncio.sleep(POLL_SECONDS)
