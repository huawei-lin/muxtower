"""Stitched multi-segment conversation reading across in-place agent switches.

When a session has switched between agent runtimes (`session_segments`), each segment covers
`(start_seq, end_seq]` in its own runtime's transcript format. This module reads each segment
with its own format reader, filters out internal `[muxtower:handoff]` sync turns, inserts clean
`switch` divider items between segments, and projects every item into a monotonic global seq space
(`segment_index * SEGMENT_STRIDE + local_seq`).
"""

from __future__ import annotations

import logging
import os
import sys
import threading
from collections import OrderedDict
from collections.abc import Callable
from typing import TYPE_CHECKING

from muxtower.claude_conversation import MAX_ITEMS
from muxtower.errors import NotFound, Unavailable
from muxtower.sessions.handoff import filter_handoff_turns
from muxtower.sessions.models import AgentSwitch, Conversation, ConversationItem, ConversationItemKind
from muxtower.sessions.segments import (
    SEGMENT_STRIDE,
    SessionSegment,
    divider_seq,
    segment_seq,
    split_seq,
)
from muxtower.sessions.transcript_formats import kind_of
from muxtower.sessions.transcript_reads import _iter_lines

if TYPE_CHECKING:
    from muxtower.sessions.transcripts import Transcripts

logger = logging.getLogger("muxtower.stitched")

READ_BATCH = 512
ENDED_KEPT = 8  # ended segments kept as read, each at most its format's MAX_ITEMS
_ended: OrderedDict[tuple[object, ...], list[ConversationItem]] = OrderedDict()
_ended_lock = threading.Lock()


def stitched_thread(session_id: str) -> str:
    """Stable conversation thread id across agent switches so clients never wipe earlier segments."""
    return f"segmented:{session_id}"


def switch_divider_item(seg: SessionSegment) -> ConversationItem:
    """The synthetic divider item placed at the boundary where `seg` opened (segment_index > 0)."""
    return ConversationItem(
        seq=divider_seq(seg.segment_index),
        at=seg.switched_at,
        kind=ConversationItemKind.SWITCH,
        text=seg.handoff_summary,
        switch=AgentSwitch(
            from_runtime=seg.from_runtime or "",
            from_label=seg.from_runtime_label or seg.from_runtime or "Previous agent",
            to_runtime=seg.runtime,
            to_label=seg.runtime_label,
            mode=seg.handoff_mode or "none",
            status=seg.handoff_status or "synced",
            summary=seg.handoff_summary,
            error=seg.handoff_error,
            handoff_file=seg.handoff_file,
        ),
    )


def read_transcript_slice(
    path: str,
    key: str | None,
    *,
    start_seq: int = 0,
    end_seq: int | None = None,
) -> list[ConversationItem]:
    """Reads all items from `path` in `(start_seq, end_seq]` using its runtime's transcript format."""
    kind = kind_of(key, path)
    if kind.store is not None:
        try:
            stored = kind.store(path)
            raw_items = stored.after(0, sys.maxsize)
        except (Unavailable, OSError):
            return []
    else:
        if (kind.public and not kind.public(path)) or (kind.parent and kind.parent(path) is not None):
            return []
        if not os.path.isfile(path):
            return []
        builder = kind.builder()
        batch: list[bytes] = []
        try:
            for _, raw in _iter_lines(kind, path):
                batch.append(raw.rstrip(b"\r\n"))
                if len(batch) >= READ_BATCH:
                    builder.feed_lines(batch)
                    batch = []
            if batch:
                builder.feed_lines(batch)
        except OSError as exc:
            logger.warning("stitched read failed for %s: %s", path, exc)
            return []
        raw_items = builder.after(0, sys.maxsize)

    out: list[ConversationItem] = []
    for item in raw_items:
        if item.seq <= start_seq:
            continue
        if end_seq is not None and item.seq > end_seq:
            continue
        out.append(item)
    return out


def _read_ended_slice(path: str, key: str | None, *, start_seq: int, end_seq: int | None) -> list[ConversationItem]:
    """`read_transcript_slice` of an ended segment: history, so read once for as long as its file stays as it was.
    One reader at a time: those asking together wait for the first rather than each parsing it (a forked
    conversation can be hundreds of megabytes, and the view stays blank until it is read)."""
    kind = kind_of(key, path)
    hidden = (kind.public and not kind.public(path)) or (kind.parent and kind.parent(path) is not None)
    try:
        info = None if kind.store is not None or hidden else kind.stat(path)
    except OSError:
        info = None
    if info is None:  # a store of its agent's own, or nothing to read: no file whose state says it is the same
        return read_transcript_slice(path, key, start_seq=start_seq, end_seq=end_seq)
    what = (path, key, start_seq, end_seq, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    with _ended_lock:
        if (items := _ended.get(what)) is None:
            items = read_transcript_slice(path, key, start_seq=start_seq, end_seq=end_seq)
            if items:  # none may be a read that failed: tried again next time
                _ended[what] = items
                while len(_ended) > ENDED_KEPT:
                    _ended.popitem(last=False)
        else:
            _ended.move_to_end(what)
        return list(items)


def read_segment_raw_items(
    seg: SessionSegment,
    *,
    live_path: str | None = None,
    live_reader: Callable[[], list[ConversationItem]] | None = None,
    transcripts: Transcripts | None = None,
) -> list[ConversationItem]:
    """Reads raw items (before handoff filtering and seq remapping) for one segment."""
    if seg.end_seq is None and live_reader is not None:
        raw = live_reader()
        return [i for i in raw if i.seq > seg.start_seq]
    path = live_path if (seg.end_seq is None and live_path) else seg.transcript_path
    if not path:
        return []
    if seg.end_seq is None and transcripts is not None:
        try:
            conv = transcripts.conversation(seg.session_id, path, 0, MAX_ITEMS, seg.transcript_key)
            return [i for i in conv.items if i.seq > seg.start_seq]
        except (Unavailable, OSError):
            return []
    read = read_transcript_slice if seg.end_seq is None else _read_ended_slice
    return read(path, seg.transcript_key, start_seq=seg.start_seq, end_seq=seg.end_seq)


def read_segment_display_items(
    seg: SessionSegment,
    *,
    live_path: str | None = None,
    live_reader: Callable[[], list[ConversationItem]] | None = None,
    transcripts: Transcripts | None = None,
) -> list[ConversationItem]:
    """Reads visible items for `seg`, prepending its switch divider (when index > 0), stripping internal handoff turns,
    and projecting every item's seq into the global stitched namespace."""
    items: list[ConversationItem] = []
    if seg.segment_index > 0:
        items.append(switch_divider_item(seg))
    raw = read_segment_raw_items(seg, live_path=live_path, live_reader=live_reader, transcripts=transcripts)
    visible = filter_handoff_turns(raw)
    for item in visible:
        items.append(item.model_copy(update={"seq": segment_seq(seg.segment_index, item.seq)}))
    return items


def stitched_conversation(
    session_id: str,
    segments: list[SessionSegment],
    *,
    after: int,
    limit: int,
    around: int | None = None,
    before: int | None = None,
    live_path: str | None = None,
    live_reader: Callable[[], list[ConversationItem]] | None = None,
    transcripts: Transcripts | None = None,
) -> Conversation:
    """Stitches all segments of `session_id` into one unified Conversation response."""
    all_items: list[ConversationItem] = []
    last_index = segments[-1].segment_index if segments else -1
    for seg in segments:
        is_last = seg.segment_index == last_index and seg.end_seq is None
        seg_items = read_segment_display_items(
            seg,
            live_path=live_path if is_last else None,
            live_reader=live_reader if is_last else None,
            transcripts=transcripts,
        )
        all_items.extend(seg_items)

    latest_seq = all_items[-1].seq if all_items else 0
    if before is not None:
        selected = [i for i in all_items if i.seq < before][-limit:]
        return Conversation(
            session_id=session_id,
            items=selected,
            latest_seq=0,
            thread=stitched_thread(session_id),
            numbering="segmented",
        )
    if around is not None:
        selected = [i for i in all_items if i.seq >= around][:limit]
        return Conversation(
            session_id=session_id,
            items=selected,
            latest_seq=latest_seq,
            thread=stitched_thread(session_id),
            numbering="segmented",
        )
    if after > 0:
        selected = [i for i in all_items if i.seq > after][:limit]
    else:
        selected = all_items[-limit:] if limit > 0 else []
    return Conversation(
        session_id=session_id,
        items=selected,
        latest_seq=latest_seq,
        thread=stitched_thread(session_id),
        numbering="segmented",
    )


def resolve_segment_inline(
    segments: list[SessionSegment],
    global_seq: int,
    live_path: str | None,
) -> tuple[SessionSegment, str, int]:
    """Resolves a stitched `global_seq` to `(segment, transcript_path, local_seq)` for inline media lookup."""
    seg_idx, local_seq = split_seq(global_seq)
    if local_seq <= 0:
        raise NotFound("the conversation shows no such image")
    seg = next((s for s in segments if s.segment_index == seg_idx), None)
    if seg is None:
        raise NotFound("the conversation shows no such image")
    path = live_path if (seg.end_seq is None and live_path) else seg.transcript_path
    if not path:
        raise NotFound("the conversation shows no such image")
    return seg, path, local_seq


def map_live_news(
    seg: SessionSegment,
    items: list[ConversationItem],
    *,
    suppress_until_prompt: bool = False,
) -> tuple[list[ConversationItem], bool]:
    """Filters and remaps live polled items from the active segment.

    Returns `(mapped_items, still_suppressing_handoff)` so streaming polls hide internal handoff prompts
    and their immediate acknowledgement replies across chunk boundaries.
    """
    from muxtower.sessions.handoff import is_handoff_prompt

    out: list[ConversationItem] = []
    skipping = suppress_until_prompt
    for item in items:
        if item.seq <= seg.start_seq:
            continue
        if item.kind == ConversationItemKind.PROMPT:
            if is_handoff_prompt(item.text):
                skipping = True
                continue
            skipping = False
            out.append(item.model_copy(update={"seq": segment_seq(seg.segment_index, item.seq)}))
            continue
        if skipping:
            continue
        out.append(item.model_copy(update={"seq": segment_seq(seg.segment_index, item.seq)}))
    return out, skipping


__all__ = [
    "SEGMENT_STRIDE",
    "map_live_news",
    "read_segment_display_items",
    "read_segment_raw_items",
    "read_transcript_slice",
    "resolve_segment_inline",
    "stitched_conversation",
    "stitched_thread",
    "switch_divider_item",
]
