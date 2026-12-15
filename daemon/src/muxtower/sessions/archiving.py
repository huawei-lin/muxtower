"""Archiving a session: ending it wherever it runs, then keeping it to read (`SessionArchive`), with what
starts it again (`relaunch_of`, `recovery/`)."""

import json
import logging
from collections.abc import Callable

from muxtower.agents.home import AgentHome
from muxtower.sessions.archive import SessionArchive
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.endable import ends_when_archived
from muxtower.sessions.interrupted import agent_id_of
from muxtower.sessions.ports import ConversationLookup, SessionRecord

logger = logging.getLogger(__name__)

ARCHIVED_ITEMS = 400  # of a conversation that has no transcript, kept when it is archived


def relaunch_of(record: SessionRecord | None, transcript: str | None) -> str | None:
    """What starts an archived session again: its options, the agent's own id (else from its transcript's
    name), how it was named, when it started. None for a session muxtower does not run here."""
    if record is None:
        return None
    return json.dumps({
        "launch_args": record.launch_args,
        "agent_id": record.agent_id or agent_id_of(transcript),
        "account": record.account.model_dump(mode="json") if record.account else None,
        "launch_home": record.launch_home,
        "named": record.named,
        "named_at": record.named_at.isoformat() if record.named_at else None,
        "auto_approve": record.auto_approve,
        "created_at": record.created_at.isoformat(),
    })  # fmt: skip


class Archiver:
    def __init__(self, directory: SessionDirectory, archive: SessionArchive) -> None:
        self.directory = directory
        self.archive_store = archive
        self.archived: Callable[[str], object] | None = None  # set by the app: told each session archived here
        self.keep_child: Callable[[str], bool] | None = None  # true: leave this child session alone on cascade
        self.child_archived: Callable[[str, str], object] | None = None  # (child_id, starter_id)

    def archive(self, session_id: str) -> bool:
        """On Remote Control archived there first (if that fails, nothing has changed), then ended where
        it runs (its tmux pane closed, here or on its node), its conversation kept: the transcript it
        was read from, else the items it had. True; False for a session muxtower cannot end (Claude's
        desktop app's, `endable.py`), which is only hidden here, and not archived on Remote Control."""
        return self._archive(session_id, set())

    def _archive(self, session_id: str, seen: set[str]) -> bool:
        seen.add(session_id)
        directory = self.directory
        session = directory.require(session_id, "archive")
        seen.add(session.id)
        if not ends_when_archived(session):
            directory.hide(session.id, True)
            return False
        own = directory.source_of(session.id)
        transcript = directory.local.transcript_of(session.id) if own is None else None
        if transcript is None and own is None and session.interrupted_at:
            # Its agent is not running: its transcript found by the conversation's own id, if it is here.
            record = directory.local.repo.get(session.id)
            if isinstance(directory.processes, ConversationLookup) and record and record.agent_id:
                if record.account is not None:
                    readers = directory.local.account_readers
                    home = AgentHome(record.account.runtime, record.account.root)
                    transcript = readers.transcript(home, record.agent_id) if readers else None
                else:
                    transcript = directory.processes.transcript_for(record.agent_id)
        items = None
        if transcript is None and session.capabilities.conversation:
            items = directory.conversation(session.id, 0, ARCHIVED_ITEMS).items
        # Remote Control first; then where it runs: a source's own session (a node's, Codex's), or tmux here.
        # A node's session that also runs Remote Control is archived there too: its node has no Remote
        # Control to do it.
        for remote_id in dict.fromkeys(filter(None, (session.remote_id, None if own is None else session.id))):
            if remote := directory.source_of(remote_id):
                remote.archive(remote_id)
        relaunch = relaunch_of(directory.local.repo.get(session.id), transcript) if own is None else None
        if own is None:
            directory.local.close(session.id)
        self.archive_store.keep(session, transcript, items, relaunch)
        if self.archived is not None:
            try:
                self.archived(session.id)
            except Exception:  # archived all the same: what follows on it is logged, never undoes it
                logger.exception("after archiving %s", session.id)
        self.archive_children(session.id, seen)
        return True

    def archive_children(self, starter_id: str, _seen: set[str] | None = None) -> list[str]:
        """Archive active, unpinned sub-agent sessions started by `starter_id` (recursively)."""
        marks = getattr(self.directory, "marks", None)
        if marks is None or not hasattr(marks, "started_by"):
            return []
        seen = _seen if _seen is not None else {starter_id}
        archived: list[str] = []
        for child_id in marks.started_by(starter_id):
            if child_id in seen or marks.get(child_id).pinned:
                continue
            if self.keep_child is not None and self.keep_child(child_id):
                continue
            child = self.directory.find(child_id)
            if child is None or child.archived_at is not None:
                continue
            try:
                if self._archive(child_id, seen):
                    archived.append(child_id)
                    if self.child_archived is not None:
                        try:
                            self.child_archived(child_id, starter_id)
                        except Exception:
                            logger.exception("after cascading archive of %s", child_id)
            except Exception:  # one child failing never blocks archiving the parent or other children
                logger.exception("could not cascade archive child %s of %s", child_id, starter_id)
        return archived
