"""When a session's agent got past its trust dialog, as its daemon sees it: the first message to the agent in the
session's own transcript, written after the session started (`SessionRecord.conversed_at`). A launch alone,
a dialog denied, an `agent_id` a hook named, or an old conversation resumed in a new folder are not it. Only for
a runtime with a `team_trust` rule: another runtime asks no trust, so its conversations seed nothing (the hub's
team folders, `marks.py`)."""

import asyncio
import logging
import os
from datetime import UTC, datetime

from muxtower.runtimes.spec import Runtime
from muxtower.sessions.models import ConversationItemKind
from muxtower.sessions.service import SessionService
from muxtower.sessions.transcript_formats import kind_of
from muxtower.sessions.transcripts import builder_for

logger = logging.getLogger("muxtower.team_trust")
POLL_SECONDS = 5.0
TAIL_BYTES = 4_000_000  # a message written since the session started is near the end when it is first seen
STORED_ITEMS = 200


def has_team_trust(runtime: Runtime | None) -> bool:
    """Whether muxtower may answer this runtime's trust dialog: a rule says it is its workspace's, and the runtime
    says what to compare (`[trust]`)."""
    return bool(runtime and runtime.config.trust is not None and any(r.team_trust for r in runtime.config.rules))


def _utc(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def conversed_since(path: str, key: str | None, since: datetime) -> datetime | None:
    """Blocking. When the transcript first holds a message to the agent written at or after `since`, else None."""
    kind = kind_of(key, path)
    if kind.store is not None:
        stored = kind.store(path)
        items = stored.after(max(0, stored.latest_seq - STORED_ITEMS), STORED_ITEMS)
    else:
        with open(path, "rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - TAIL_BYTES))
            if size > TAIL_BYTES:
                f.readline()  # the cut line
            chunk = f.read()
        builder = builder_for(path, key)
        items = builder.feed_lines(chunk.split(b"\n"))
    for item in items:
        if item.kind == ConversationItemKind.PROMPT and item.at is not None and _utc(item.at) >= _utc(since):
            return _utc(item.at)
    return None


class ConversedWatch:
    """Notes `conversed_at` for this daemon's own sessions (its transcripts are here)."""

    def __init__(self, sessions: SessionService) -> None:
        self.sessions = sessions
        self._sizes: dict[str, tuple[str, int]] = {}  # a transcript read: its size then, read again only once grown

    def check(self) -> list[str]:
        """Blocking. The sessions noted now."""
        noted = []
        for record in self.sessions.repo.list():
            if record.conversed_at or record.interrupted_at or not has_team_trust(self.sessions.runtime_of(record)):
                self._sizes.pop(record.id, None)
                continue
            path = self.sessions.transcript_of(record.id)
            if not path:
                continue
            try:
                size = (
                    os.path.getsize(path)
                    if kind_of(self.sessions.transcript_key(record.runtime), path).store is None
                    else -1
                )
            except OSError:
                continue
            if size >= 0 and self._sizes.get(record.id) == (path, size):
                continue
            self._sizes[record.id] = (path, size)
            try:
                at = conversed_since(path, self.sessions.transcript_key(record.runtime), record.created_at)
            except Exception:  # noqa: BLE001 - a transcript it cannot read: not seen yet, tried again once it grows
                logger.debug("cannot read %s for its first message", path, exc_info=True)
                continue
            if at is not None:
                self.sessions.repo.note_conversed(record.id, at)
                self._sizes.pop(record.id, None)
                noted.append(record.id)
        return noted

    async def run_loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.check)
            except Exception:
                logger.exception("noting conversations failed")
            await asyncio.sleep(POLL_SECONDS)
