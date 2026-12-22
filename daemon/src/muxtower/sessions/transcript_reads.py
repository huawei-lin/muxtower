"""On-demand transcript reads independent of the conversation follower."""

import json
import os
from collections.abc import Iterator
from typing import BinaryIO
from urllib.parse import quote

from muxtower.claude_conversation import SLOTS, ConversationBuilder
from muxtower.errors import NotFound
from muxtower.sessions.file_reading import item_linked_files
from muxtower.sessions.inline_identity import FileVersion, LocatedImages, compatible, position
from muxtower.sessions.models import Conversation, ConversationItem, MediaSource
from muxtower.sessions.transcript_formats import TranscriptKind, kind_of

# A first read takes the end of the transcript, growing until it holds enough of the conversation
# (tool output and images make some transcripts tens of megabytes).
TAILS = (4_000_000, 16_000_000, 64_000_000)
INLINE_BATCH = 50  # lines read at a time looking for a tool's result
INLINE_LINES = 5000  # how far after its call a tool's result is looked for
WINDOW_BEFORE = 40  # lines read before a searched-for item: the tool calls it answers, if any
WINDOW_BATCH = 512  # lines fed per batch when scanning a whole non-by_line transcript
EARLIER_BATCH = 8  # lines fed at a time up to `before`: few, so the items wanted are not trimmed away
INLINE_BYTES = 160 * 1024 * 1024  # room for four 25 MiB images encoded in one result


def _read_bounded_line(f: BinaryIO, limit: int, cap: int | None) -> bytes:
    """Read one line from `f`, bounded by both `limit` bytes and optional segment byte `cap`."""
    if cap is not None:
        left = cap - f.tell()
        if left <= 0:
            return b""
        limit = min(limit, left)
    return f.readline(limit)


def _iter_lines(kind: TranscriptKind, path: str) -> Iterator[tuple[int, bytes]]:
    """Yield `(1-based line number, raw bytes)` across immutable prefix segments then `path`."""
    prefixes = kind.prefixes(path) if kind.prefixes else []
    n = 0
    for seg_path, seg_end in prefixes:
        with kind.open(seg_path) as f:
            while (left := seg_end - f.tell()) > 0:
                raw = f.readline(left)
                if not raw or not raw.endswith(b"\n"):
                    break
                n += 1
                yield n, raw
    with kind.open(path) as f:
        for raw in f:
            n += 1
            yield n, raw


def _located(kind: TranscriptKind, path: str, seq: int, index: int, identity: str | None) -> str:
    """Replay just the indicated call or prompt and its bounded result. A bare ordinal
    is ambiguous once the file can have been read from a nonzero tail."""
    missing = NotFound("the conversation shows no such image")
    offset = position(identity, seq, index) if identity is not None else 0
    if kind.parent and kind.parent(path) is not None:
        raise missing
    leaf_before = FileVersion.of(path, os.stat(path))
    prefixes = kind.prefixes(path) if kind.prefixes else []
    segs: list[tuple[str, int, int, FileVersion, bool]] = []
    v_pos = 0
    for seg_path, seg_end in prefixes:
        seg_ver = FileVersion.of(seg_path, os.stat(seg_path))
        bound = min(seg_end, seg_ver.size)
        if bound > 0:
            segs.append((seg_path, v_pos, bound, seg_ver, False))
            v_pos += bound
    segs.append((path, v_pos, leaf_before.size, leaf_before, True))
    total = v_pos + leaf_before.size
    if offset >= total or (identity is None and (total > TAILS[0] or not 1 <= seq <= total)):
        raise missing
    if identity is None:
        skip = seq - 1
        seg_idx = 0
        phys = 0
        for i, (seg_path, v_start, seg_len, seg_before, is_leaf) in enumerate(segs):
            cap = None if is_leaf else seg_len
            with kind.open(seg_path) as f:
                if not compatible(seg_before, FileVersion.of(seg_path, os.fstat(f.fileno())), identity):
                    raise missing
                while skip > 0:
                    if cap is not None:
                        left = cap - f.tell()
                        if left <= 0:
                            break
                        skipped = f.readline(left)
                        if not skipped or not skipped.endswith(b"\n"):
                            break
                    else:
                        skipped = f.readline()
                        if not skipped:
                            raise missing
                    skip -= 1
                if skip == 0:
                    pos_in_seg = f.tell()
                    if cap is None or pos_in_seg < cap:
                        seg_idx, phys, offset = i, pos_in_seg, v_start + pos_in_seg
                        break
        else:
            raise missing
    else:
        seg_idx = next(
            (i for i, (_, v_start, seg_len, _, _) in enumerate(segs) if v_start <= offset < v_start + seg_len), -1
        )
        if seg_idx < 0:
            raise missing
        phys = offset - segs[seg_idx][1]
    builder = kind.builder()
    assert isinstance(builder, LocatedImages)
    builder._seq, builder.inline_for = seq - 1, seq
    remaining = INLINE_BYTES
    lines_left = INLINE_LINES + 1
    started = False
    for i in range(seg_idx, len(segs)):
        seg_path, v_start, seg_len, seg_before, is_leaf = segs[i]
        cap = None if is_leaf else seg_len
        with kind.open(seg_path) as f:
            if not compatible(seg_before, FileVersion.of(seg_path, os.fstat(f.fileno())), identity):
                raise missing
            if not started:
                if phys:
                    f.seek(phys - 1)
                    if f.read(1) != b"\n":
                        raise missing
                builder.byte_offset = v_start + phys
            else:
                builder.byte_offset = v_start
            while lines_left > 0:
                raw = _read_bounded_line(f, remaining + 1, cap)
                if not raw:
                    break
                remaining -= len(raw)
                if remaining < 0 or not raw.endswith(b"\n"):
                    raise missing
                builder.feed_lines([raw[:-1]])
                lines_left -= 1
                if not started:
                    started = True
                    if builder.inline_found is None and seq not in builder.origins:
                        raise missing
                if (images := builder.inline_found) is not None:
                    if not 0 <= index < len(images):
                        raise missing
                    if identity is not None and not any(
                        m.index == index and m.inline_id == identity for m in builder.items[seq].media
                    ):
                        raise missing
                    if not compatible(
                        seg_before, FileVersion.of(seg_path, os.fstat(f.fileno())), identity
                    ) or not compatible(seg_before, FileVersion.of(seg_path, os.stat(seg_path)), identity):
                        raise missing
                    if not is_leaf and not compatible(leaf_before, FileVersion.of(path, os.stat(path)), identity):
                        raise missing
                    return images[index][1]
    raise missing


def read_before(kind: TranscriptKind, path: str, start: int, before: int, limit: int) -> list[ConversationItem]:
    """The latest `limit` items before `before`, numbered as a read from byte `start` numbers them: read on from the
    file's start, the lines ahead of `start` counting down to it."""
    ahead = read = 0  # `start` counts across a paginated fork's prefixes, as `_iter_lines` reads them
    for _, raw in _iter_lines(kind, path):
        if read >= start:
            break
        read += len(raw)
        ahead += 1
    builder = kind.builder()
    builder._seq = -ahead
    if isinstance(builder, ConversationBuilder):  # it takes no event numbered at or before the last it saw
        builder.latest_event_seq = -ahead
    if isinstance(builder, LocatedImages):
        builder.byte_offset = 0
    batch: list[bytes] = []
    passed = False
    for _, raw in _iter_lines(kind, path):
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
            if kind.parent and kind.parent(path) is not None:
                return Conversation(session_id=session_id, items=[], latest_seq=0)
            builder = kind.builder()
            prefixes = kind.prefixes(path) if kind.prefixes else []
            segments: list[tuple[str, int | None]] = [*prefixes, (path, None)]
            v_pos = 0
            for seg_path, seg_end in segments:
                with kind.open(seg_path) as f:
                    if isinstance(builder, LocatedImages):
                        builder.byte_offset = v_pos
                    batch: list[bytes] = []
                    while True:
                        if seg_end is not None:
                            left = seg_end - f.tell()
                            if left <= 0:
                                break
                            raw = f.readline(left)
                        else:
                            raw = f.readline()
                        if not raw or not raw.endswith(b"\n"):
                            break
                        batch.append(raw[:-1])
                        if len(batch) >= WINDOW_BATCH:
                            builder.feed_lines(batch)
                            batch = []
                    if batch:
                        builder.feed_lines(batch)
                if seg_end is not None:
                    v_pos += seg_end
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
            for n, raw in _iter_lines(kind, path):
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

    def links(self, path: str, target: str, key: str | None = None) -> bool:
        """Blocking: whether an item of the whole transcript links the local file `target` (`sessions/files.py`),
        by the same rules as the items kept. For a file linked further back than the items kept in memory."""
        kind = kind_of(key, path)
        base = os.path.basename(target.rstrip("/")) or target
        encoded = quote(base, safe="")
        needles = {
            base.encode(),
            json.dumps(base)[1:-1].encode(),
            encoded.encode(),
            json.dumps(encoded)[1:-1].encode(),
        }
        try:
            for n, raw in _iter_lines(kind, path):
                if not any(needle in raw for needle in needles):
                    continue
                builder = kind.builder()
                builder._seq = n - 1
                items = builder.feed_lines([raw])
                if any(target in item_linked_files(item) for item in items):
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
