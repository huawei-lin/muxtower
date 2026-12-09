"""What Continue in terminal keeps of the Remote Control session it closes, so archive = end + keep holds on
every path: its archived entry (`SessionArchive`: its last view, its conversation as muxtower read it) is
written before it is archived on the Claude account, and taken out again only once it runs in its pane (the
pane has its whole transcript) or when Remote Control still has it active (nothing was closed). A start that
fails leaves the entry, readable, with a note at its end saying why."""

import json
import logging
import threading
from datetime import UTC, datetime

from muxtower.sessions.archive import SessionArchive
from muxtower.sessions.archiving import ARCHIVED_ITEMS
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.models import ConversationItem, ConversationItemKind, ItemStatus, Session

logger = logging.getLogger("muxtower.continuing")

NOTE = "Continue in terminal did not finish."
# Said after why a continue failed: Remote Control's API has no unarchive (only archive), the Claude app does.
AFTERWARDS = (
    "It stays archived in the Claude app: muxtower cannot unarchive it there, but writing to it in the Claude app "
    "makes it active again. Retry: Continue in terminal, in this session's menu."
)


class Keeping:
    def __init__(self, directory: SessionDirectory) -> None:
        self.directory = directory
        # What each run kept, while it runs: kept again if its entry went before the archive landed (a poll that
        # saw it used since, `SessionArchive.revive`).
        self._kept: dict[str, tuple[Session, list[ConversationItem] | None]] = {}
        self._lock = threading.Lock()

    @property
    def archive(self) -> SessionArchive | None:
        return self.directory.archive_store

    def kept(self, remote_id: str) -> bool:
        """Its archived entry is there (or there is no archive to keep one in)."""
        return self.archive is None or self.archive.record(remote_id) is not None

    def keep(self, session: Session, items: list[ConversationItem] | None = None) -> None:
        """Blocking. Its archived entry, from what muxtower reads of it now (before it is archived there), or
        from `items` when given."""
        if self.archive is None:
            return
        if items is None and session.capabilities.conversation:
            items = self.directory.conversation(session.id, 0, ARCHIVED_ITEMS).items
        self.archive.keep(session, None, items)
        with self._lock:
            self._kept[session.id] = (session, items)

    def ensure(self, remote_id: str) -> None:
        """Once it is archived there: its entry, kept again from what this run kept if it went meanwhile."""
        with self._lock:
            kept = self._kept.get(remote_id)
        if kept is not None and not self.kept(remote_id) and self.archive is not None:
            logger.info("continuing %s: its archived entry went before the archive landed: kept again", remote_id)
            self.archive.keep(kept[0], None, kept[1])

    def note(self, remote_id: str, why: str) -> None:
        """A line at the end of its kept conversation: why the continue did not finish, and what now."""
        record = self.archive.record(remote_id) if self.archive else None
        if self.archive is None or record is None:
            return
        view = Session.model_validate_json(record.session)
        items = [ConversationItem.model_validate(i) for i in json.loads(record.items or "[]")]
        items = [i for i in items if not _is_note(i)]  # the latest says it: one note, not one per Retry
        items.append(
            ConversationItem(
                seq=max((i.seq for i in items), default=0) + 1, at=datetime.now(UTC),
                kind=ConversationItemKind.RESULT, status=ItemStatus.ERROR,
                text=f"{NOTE} {why} {AFTERWARDS}",
            )
        )  # fmt: skip
        self.archive.keep(view, record.transcript, None if record.transcript else items, record.relaunch)

    def drop(self, remote_id: str) -> None:
        with self._lock:
            self._kept.pop(remote_id, None)
        if self.archive is not None and self.archive.record(remote_id) is not None:
            self.archive.delete(remote_id)
            logger.info("continuing %s: its archived entry is no longer needed", remote_id)


def _is_note(item: ConversationItem) -> bool:
    return item.kind == ConversationItemKind.RESULT and (item.text or "").startswith(NOTE)
