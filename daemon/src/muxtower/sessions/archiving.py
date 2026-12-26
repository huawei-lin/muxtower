"""Archiving a session: ending it wherever it runs, then keeping it to read (`SessionArchive`), with what
starts it again (`relaunch_of`, `recovery/`)."""

import json
import logging
from collections.abc import Callable

from muxtower.errors import Conflict, NotFound
from muxtower.sessions.archive import SessionArchive
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.endable import ends_when_archived
from muxtower.sessions.finding import LINKED, LOOKED
from muxtower.sessions.models import ConversationItem, Session
from muxtower.sessions.ports import SessionRecord
from muxtower.sessions.transcript_formats import agent_id_of

logger = logging.getLogger(__name__)

ARCHIVED_ITEMS = 400  # of a conversation that has no transcript, kept when it is archived


def relaunch_of(record: SessionRecord | None, transcript: str | None, transcript_key: str | None = None) -> str | None:
    """What starts an archived session again: its options, the agent's own id (else from its transcript's
    name), how it was named, when it started. None for a session muxtower does not run here."""
    if record is None:
        return None
    return json.dumps({
        "launch_args": record.launch_args,
        "agent_id": record.agent_id or agent_id_of(transcript, transcript_key),
        "account": record.account.model_dump(mode="json") if record.account else None,
        "launch_home": record.launch_home,
        "named": record.named,
        "named_at": record.named_at.isoformat() if record.named_at else None,
        "auto_approve": record.auto_approve,
        "created_at": record.created_at.isoformat(),
        "fork_of": record.fork_of,
        "fork_source_id": record.fork_source_id,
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
        desktop app's, `endable.py`), which is only hidden here, and not archived on Remote Control.
        The Remote Control session of a session archived already: see `_bridge`."""
        return self._archive(session_id, set())

    def _archive(self, session_id: str, seen: set[str]) -> bool:
        seen.add(session_id)
        directory = self.directory
        session = directory.get(session_id)
        seen.add(session.id)
        if session.archived_at and session.id != session_id:
            return self._bridge(session_id)
        if not session.capabilities.archive:
            raise Conflict("archiving is not available for this session")
        if not ends_when_archived(session):
            directory.hide(session.id, True)
            return False
        own = directory.source_of(session.id)
        transcript = directory.local.transcript_of(session.id) if own is None else None
        if transcript is None and own is None and session.pane_stopped:
            transcript = directory.interrupted_transcript(session.id)  # its agent not running: by its own id
        stored = None
        if transcript is None and own is None:
            transcript = stored = directory.stored_locator(session.id, session.runtime)
        items = None
        # Kept too beside a store's locator (archive = end + keep): the agent's store may lose it later (the
        # owner deletes it there, a migration), and the archive then reads these.
        if (transcript is None or stored is not None) and session.capabilities.conversation:
            items = directory.conversation(session.id, 0, ARCHIVED_ITEMS).items
        # Remote Control first; then where it runs: a source's own session (a node's, Codex's), or tmux here.
        # A node's session that also runs Remote Control is archived there too: its node has no Remote
        # Control to do it.
        for remote_id in dict.fromkeys(filter(None, (session.remote_id, None if own is None else session.id))):
            if remote := directory.source_of(remote_id):
                remote.archive(remote_id)
        relaunch = None
        if own is None:
            key = directory.local.transcript_key(session.runtime)
            local_rec = directory.local.repo.get(session.id)
            relaunch = relaunch_of(local_rec, transcript, key)
            if directory.segments is not None and directory.segments.has_segments(session.id):
                aid = (local_rec.agent_id if local_rec else None) or agent_id_of(transcript, key)
                directory.segments.update_active_ref(session.id, agent_id=aid, transcript_path=transcript)
            finder = directory.stored_finder
            if relaunch is not None and finder is not None and finder.kind(session.runtime) is not None:
                # Looked for now (`stored_locator`), so never again at start; and whether its pane was linked.
                relaunch = json.dumps({**json.loads(relaunch), LOOKED: True, LINKED: finder.linked(session.id)})
        # Kept first, then ended (archive = end + keep: nothing ends without its history); a pane that will
        # not close leaves it as it was, not archived.
        if own is not None:
            self.archive_store.keep(session, transcript, items, relaunch)
        else:
            self._keep_and_close(session, transcript, items, relaunch)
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

    def _keep_and_close(
        self, session: Session, transcript: str | None, items: list[ConversationItem] | None, relaunch: str | None
    ) -> None:
        """A pane here, kept and closed under its input lock: no message is held between the two, so each one held
        is counted in its archived view (`held_not_sent`), as it is then; one sent after waits, then finds it
        archived (409)."""
        directory = self.directory
        with directory.input_lock(session.id):
            session = session.model_copy(update={"held_inputs": directory.held_views(session.id)})
            self.archive_store.keep(session, transcript, items, relaunch)
            try:
                directory.local.close(session.id)
            except BaseException:
                try:
                    self.archive_store.delete(session.id)
                except Exception:  # the close's error is the one to tell: this one only logged
                    logger.exception("session %s: its pane did not close, and its archived entry stays", session.id)
                raise

    def _bridge(self, bridge_id: str) -> bool:
        """A Remote Control session of a muxtower session archived already (`archived_bridges.py`): ended with
        it, its history kept there, so nothing more is kept. Archived on Remote Control while it is listed there
        (True); one Remote Control says still runs somewhere muxtower cannot end is only hidden here (False)."""
        remote = self.directory.source_of(bridge_id)
        if remote is None:
            return True  # Remote Control no longer lists it
        try:
            view = remote.get(bridge_id)
        except NotFound:
            return True
        if not ends_when_archived(view):
            if self.directory.marks is not None:  # by its own id: `hide` would take it for its archived session
                self.directory.marks.hide(bridge_id, True)
            return False
        remote.archive(bridge_id)
        return True
