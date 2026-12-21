"""Bound repeat reads of growing whole-file conversations while their own session is busy."""

from time import monotonic
from typing import TYPE_CHECKING

from muxtower.search.index import SearchIndex, Source
from muxtower.search.text import item_rows
from muxtower.sessions.transcript_formats import kind_of

if TYPE_CHECKING:
    from muxtower.search.indexer import Target

ROLLOUT_MAX = 32 * 1024 * 1024
WHOLE_REINDEX_SECONDS = 15.0


class WholeFiles:
    def __init__(self, index: SearchIndex) -> None:
        self.index = index
        self._rebuilt: dict[str, float] = {}
        self.deferred = False

    def retain(self, keys: set[str]) -> None:
        self._rebuilt = {k: at for k, at in self._rebuilt.items() if k in keys}

    def read(self, t: "Target", was: Source | None, stamp: str, size: int) -> tuple[int, int]:
        """Rows and bytes. Only defer growth, never a new owner, truncation or an idle session."""
        if size > ROLLOUT_MAX:
            return 0, 0
        last = self._rebuilt.get(t.key)
        if t.busy and was and was.session == t.session and size > was.offset and last is not None:
            if monotonic() - last < WHOLE_REINDEX_SECONDS:
                self.deferred = True
                return 0, 0
        assert t.path is not None
        kind = kind_of(t.transcript_format, t.path)
        prefixes = kind.prefixes(t.path) if kind.prefixes else []
        total = sum(end for _, end in prefixes) + size
        if total > ROLLOUT_MAX:
            return 0, 0
        try:
            builder = kind.builder()
            for seg_path, seg_end in prefixes:
                with kind.open(seg_path) as f:
                    *prefix_lines, _ = f.read(seg_end).split(b"\n")
                    if prefix_lines:
                        builder.feed_lines(prefix_lines)
            with kind.open(t.path) as f:
                builder.feed_lines(f.read().splitlines())
        except OSError:
            return 0, 0
        items = builder.after(0, len(builder.items) or 1)
        added = self.index.add(Source(t.key, t.session, size, 0, stamp), item_rows(items), replace=True)
        self._rebuilt[t.key] = monotonic()
        return added, total
