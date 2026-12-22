"""On-demand transcript reads independent of the conversation follower."""

import json
import os

from muxtower.claude_conversation import SLOTS, ConversationBuilder
from muxtower.errors import NotFound
from muxtower.sessions.inline_identity import FileVersion, LocatedImages, compatible, position
from muxtower.sessions.models import Conversation, ConversationItem, MediaSource
from muxtower.sessions.transcript_formats import TranscriptKind, kind_of

# A first read takes the end of the transcript, growing until it holds enough of the conversation
# (tool output and images make some transcripts tens of megabytes).
TAILS = (4_000_000, 16_000_000, 64_000_000)
INLINE_BATCH = 50  # lines read at a time looking for a tool's result
INLINE_LINES = 5000  # how far after its call a tool's result is looked for
WINDOW_BEFORE = 40  # lines read before a searched-for item: the tool calls it answers, if any
EARLIER_BATCH = 8  # lines fed at a time up to `before`: few, so the items wanted are not trimmed away
INLINE_BYTES = 160 * 1024 * 1024  # room for four 25 MiB images encoded in one result


def _located(kind: TranscriptKind, path: str, seq: int, index: int, identity: str | None) -> str:
    """Replay just the indicated call or prompt and its bounded result. A bare ordinal
    is ambiguous once the file can have been read from a nonzero tail."""
    missing = NotFound("the conversation shows no such image")
    offset = position(identity, seq, index) if identity is not None else 0
    before = FileVersion.of(path, os.stat(path))
    if offset >= before.size or (identity is None and (before.size > TAILS[0] or not 1 <= seq <= before.size)):
        raise missing
    if kind.parent and kind.parent(path) is not None:
        raise missing
    builder = kind.builder()
    assert isinstance(builder, LocatedImages)
    with kind.open(path) as f:
        if not compatible(before, FileVersion.of(path, os.fstat(f.fileno())), identity):
            raise missing
        if identity is None:
            for _ in range(seq - 1):
                if not f.readline():
                    raise missing
            offset = f.tell()
        elif offset:
            f.seek(offset - 1)
            if f.read(1) != b"\n":
                raise missing
        builder.byte_offset = offset
        builder._seq, builder.inline_for = seq - 1, seq
        remaining = INLINE_BYTES
        for n in range(INLINE_LINES + 1):
            raw = f.readline(remaining + 1)
            remaining -= len(raw)
            if remaining < 0 or not raw.endswith(b"\n"):
                raise missing
            builder.feed_lines([raw[:-1]])
            if n == 0 and builder.inline_found is None and seq not in builder.origins:
                raise missing
            if (images := builder.inline_found) is not None:
                if not 0 <= index < len(images):
                    raise missing
                if identity is not None and not any(
                    m.index == index and m.inline_id == identity for m in builder.items[seq].media
                ):
                    raise missing
                if not compatible(before, FileVersion.of(path, os.fstat(f.fileno())), identity) or not compatible(
                    before, FileVersion.of(path, os.stat(path)), identity
                ):
                    raise missing
                return images[index][1]
    raise missing


def read_before(kind: TranscriptKind, path: str, start: int, before: int, limit: int) -> list[ConversationItem]:
    """The latest `limit` items before `before`, numbered as a read from byte `start` numbers them: read on from the
    file's start, the lines ahead of `start` counting down to it."""
    with kind.open(path) as f:
        ahead, left = 0, start
        while left > 0 and (chunk := f.read(min(left, 1 << 20))):
            ahead += chunk.count(b"\n")
            left -= len(chunk)
    builder = kind.builder()
    builder._seq = -ahead
    if isinstance(builder, ConversationBuilder):  # it takes no event numbered at or before the last it saw
        builder.latest_event_seq = -ahead
    if isinstance(builder, LocatedImages):
        builder.byte_offset = 0
    with kind.open(path) as f:
        batch: list[bytes] = []
        passed = False
        for raw in f:
            if not raw.endswith(b"\n"):
                break
            batch.append(raw[:-1])
            if len(batch) >= EARLIER_BATCH:
                builder.feed_lines(batch)
                batch = []
                if passed:  # one batch past it: the results of the last calls before it are in
                    break
                passed = max(builder.items, default=before - 1) >= before
        builder.feed_lines(batch)
    return [builder.items[s] for s in sorted(builder.items) if s < before][-limit:]


class TranscriptReads:
    def version(self, path: str, key: str | None) -> object:
        kind = kind_of(key, path)
        if not kind.located_images:
            return path, kind.key
        try:
            return FileVersion.of(path, os.stat(path))
        except OSError as exc:
            raise NotFound("the transcript cannot be read") from exc

    def window(self, session_id: str, path: str, seq: int, limit: int, key: str | None) -> Conversation:
        """The items from `seq` on, read from the transcript where they are (a search led there, further
        back than the latest kept): where its format's seq says its line (`by_line`), only a few lines before
        it and `limit` after are read; another is read on from its start."""
        kind = kind_of(key, path)
        if kind.store is not None:
            return Conversation(session_id=session_id, items=kind.store(path).after(seq - 1, limit), latest_seq=0)
        if kind.public and not kind.public(path):
            return Conversation(session_id=session_id, items=[], latest_seq=0)
        if not kind.by_line:
            builder = kind.builder()
            with kind.open(path) as f:
                if isinstance(builder, LocatedImages):
                    builder.byte_offset = 0
                    builder.feed_lines(f.read().split(b"\n")[:-1])
                else:
                    builder.feed_lines(f.read().splitlines())
            return Conversation(session_id=session_id, items=builder.after(seq - 1, limit), latest_seq=0)
        line = max(1, seq // SLOTS)
        start = max(1, line - WINDOW_BEFORE)
        lines: list[bytes] = []
        with kind.open(path) as f:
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
        kind = kind_of(key, path)
        needles = {written.encode(), json.dumps(written)[1:-1].encode()}
        try:
            with kind.open(path) as f:
                for n, raw in enumerate(f, 1):
                    if not any(needle in raw for needle in needles):
                        continue
                    builder = kind.builder()
                    builder._seq = n - 1
                    items = builder.feed_lines([raw])
                    if any(m.source == MediaSource.FILE and m.path == written for i in items for m in i.media):
                        return True
        except OSError:
            return False
        return False

    def inline(self, path: str, seq: int, index: int, key: str | None, inline_id: str | None = None) -> str:
        """Blocking: the base64 of the `index`th image in the result of the tool call `seq` (`sessions/inline.py`),
        read again from the transcript: from that call's line on, until its result. NotFound when there is none."""
        kind = kind_of(key, path)
        if kind.located_images:
            try:
                return _located(kind, path, seq, index, inline_id)
            except OSError as exc:
                raise NotFound("the transcript cannot be read") from exc
        if inline_id is not None:
            raise NotFound("the conversation shows no such image")
        if kind.store is not None:
            if (data := kind.store(path).image(seq, index)) is None:
                raise NotFound("the conversation shows no such image")
            return data
        line = seq // SLOTS if kind.by_line else seq
        builder = kind.builder()
        builder._seq, builder.inline_for = line - 1, seq
        batch: list[bytes] = []
        try:
            with kind.open(path) as f:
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
