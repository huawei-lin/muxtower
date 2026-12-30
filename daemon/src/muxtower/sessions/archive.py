"""Archived sessions: ended by the owner, kept to read.

Archiving ends the agent (its tmux pane closes; a Remote Control session is archived there too) and
keeps its last view and where its conversation can be read: the Claude Code transcript when there is
one (the file stays after the process ends), else the conversation as it was then. An archived session
is listed under Archived only, read-only; deleting it there forgets it (a transcript file is left alone).

Archived on Remote Control is only filed away: the app it runs in (Claude Desktop) keeps it, and written
to there it is active again. One listed again with something newer than its archiving is taken back out
of the archive (`revive`), so it is listed where it runs instead of missing.

Kept in memory, written through to SQLite.
"""

import json
import logging
import threading
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from muxtower.errors import Conflict, Unavailable
from muxtower.runtimes.models import AgentState, Queue
from muxtower.sessions.models import Capabilities, Conversation, ConversationItem, ResumeBlock, Session, StateSource
from muxtower.sessions.ports import ArchiveRecord, ArchiveRepository
from muxtower.sessions.transcripts import Transcripts

logger = logging.getLogger("muxtower.archive")

READ_ONLY = Capabilities(screen=False, conversation=False, keys=[], resize=False, terminate=True, rename=False)


# Whether each archived session can be started again, and if not why (`Resumability.resumable_all`).
Judge = Callable[[list[tuple[ArchiveRecord, Session]]], list[ResumeBlock | None]]
CANNOT = ResumeBlock(code="runtime", reason="it cannot be started again here")


def _view(record: ArchiveRecord, view: Session, blocked: ResumeBlock | None, *, can_fork: bool = False) -> Session:
    """Its last view (`view`, as kept), at rest: nothing runs, waits or can be typed into any more; whether
    it can be started again (`blocked`)."""
    readable = record.transcript is not None or record.items is not None
    return view.model_copy(
        update={
            "capabilities": READ_ONLY.model_copy(
                update={"conversation": readable, "resume": blocked is None, "fork": blocked is None and can_fork}
            ),
            "resume_blocked": blocked,
            "archived_at": record.archived_at,
            "sleeping": False,
            "tmux_socket": None,
            "tmux_session": None,
            "tmux_pane": None,
            "remote_id": None,
            "alt_screen": False,
            "terminal_attached": False,
            "unread": False,
            "hidden": False,
            "pinned": False,
            "state": AgentState.IDLE,
            "state_source": StateSource.DEFAULT,
            "matched_rule": None,
            "needs_attention": False,
            "queue": Queue.NONE,
            "background_tasks": [],
            "goal": None,
            "held_inputs": [],
            "pending": None,
            "trigger_approvals": [],
            "active_triggers": [],
            "auto_approve": False,
            "can_auto_approve": False,
        }
    )


class SessionArchive:
    def __init__(
        self, repo: ArchiveRepository, transcripts: Transcripts | None = None,
        hide_after_days: Callable[[], int] = lambda: 0,
    ) -> None:  # fmt: skip
        self.repo = repo
        self.hide_after_days = hide_after_days
        self.transcripts = transcripts
        self.transcript_key: Callable[[str], str | None] = lambda _: None  # a runtime's transcript format (app)
        self.deleted: Callable[[str], None] | None = None  # set by the app: what else goes with its copy
        self._lock = threading.Lock()
        self._records = {r.session_id: r for r in repo.list()}
        self.judge: Judge | None = None  # set by the recovery service, which starts them again
        self.can_fork_runtime: Callable[[str], bool] = lambda _: False  # whether a runtime can fork (set by app)
        self.on_kept: Callable[[str], None] | None = None  # set by the recovery service: archived (again) here
        # Each record's view, read once: kept while the record is the same object (a change replaces it)
        # and so is whether it can be started again. Listed sessions are never changed in place.
        self._kept: dict[str, tuple[ArchiveRecord, Session, ResumeBlock | None, bool, Session]] = {}
        self._kept_lock = threading.Lock()

    def _views(self, records: list[ArchiveRecord]) -> list[Session]:
        with self._kept_lock:
            kept = {r.session_id: k for r in records if (k := self._kept.get(r.session_id)) and k[0] is r}
        parsed = [(r, kept[r.session_id][1] if r.session_id in kept else Session.model_validate_json(r.session))
                  for r in records]  # fmt: skip
        blocks = self.judge(parsed) if self.judge else [CANNOT] * len(parsed)
        views: list[Session] = []
        fresh: dict[str, tuple[ArchiveRecord, Session, ResumeBlock | None, bool, Session]] = {}
        for (record, view), blocked in zip(parsed, blocks, strict=True):
            forkable = blocked is None and self.can_fork_runtime(view.runtime)
            was = kept.get(record.session_id)
            shown = (
                was[4]
                if was and was[2] == blocked and was[3] == forkable
                else _view(record, view, blocked, can_fork=forkable)
            )
            fresh[record.session_id] = (record, view, blocked, forkable, shown)
            views.append(shown)
        with self._kept_lock:
            if len(records) > 1:
                self._kept = {k: v for k, v in self._kept.items() if k in self._records}
            self._kept.update(fresh)
        return views

    def ended(self) -> set[str]:
        """What live lists leave out: archived sessions, and the Remote Control sessions they were, while a
        source still lists them (until its next poll)."""
        with self._lock:
            return {i for r in self._records.values() for i in (r.session_id, r.remote_id) if i}

    def ids(self) -> set[str]:
        """Every archived session's id, listed or not (`hide_after_days`)."""
        with self._lock:
            return set(self._records)

    def revive(self, listed: Iterable[Session]) -> None:
        """Out of the archive: each archived session a source lists again, used since it was archived. By its
        own id only: a tmux pane's Remote Control session listed again (its log written to once the pane had
        closed) brings back no pane, and the pane's archived entry is its history: it stays."""
        with self._lock:
            by_id = dict(self._records)
            used = {
                record.session_id
                for session in listed
                if (record := by_id.get(session.id)) and session.updated_at and session.updated_at > record.archived_at
            }
        for session_id in used:
            logger.info("session %s was used again since it was archived: listed again", session_id)
            self.delete(session_id)

    def views(self) -> list[Session]:
        """What the Archived list shows: those archived within `hide_after_days` (0: all). The others are
        kept (and open by id), just no longer listed."""
        with self._lock:
            records = list(self._records.values())
        days = self.hide_after_days()
        if days > 0:
            since = datetime.now(UTC) - timedelta(days=days)
            records = [r for r in records if r.archived_at >= since]
        return self._views(records)

    def unplaced(self, source: str) -> list[str]:
        """The archived sessions of `source` that name no parent: archived before forks were told, some
        may be one (`place`)."""
        with self._lock:
            records = list(self._records.values())
        return [
            r.session_id for r in records
            if (view := Session.model_validate_json(r.session)).source == source and not view.fork_of
        ]  # fmt: skip

    def place(self, session_id: str, parent: str) -> None:
        """An archived session, found to be a fork of `parent` since."""
        with self._lock:
            record = self._records.get(session_id)
            if record is None:
                return
            view = Session.model_validate_json(record.session).model_copy(update={"fork_of": parent})
            record = replace(record, session=view.model_dump_json())
            self._records[session_id] = record
        self.repo.add(record)

    def get(self, session_id: str) -> Session | None:
        with self._lock:
            record = self._records.get(session_id)
        return self._views([record])[0] if record else None

    def record(self, session_id: str) -> ArchiveRecord | None:
        with self._lock:
            return self._records.get(session_id)

    def records(self) -> list[ArchiveRecord]:
        """Every archived session's record, listed or not."""
        with self._lock:
            return list(self._records.values())

    def found(self, record: ArchiveRecord, transcript: str | None, relaunch: str) -> bool:
        """Its conversation looked for since it was archived (`finding.py`): kept with what resumes it (and that it
        was looked for), and where to read it when found, unless the record changed meanwhile (resumed, deleted,
        archived again). Whether it was."""
        with self._lock:
            if self._records.get(record.session_id) is not record:
                return False
            changed = replace(record, transcript=transcript or record.transcript, relaunch=relaunch)
            self.repo.add(changed)
            self._records[record.session_id] = changed
            return True

    def conversation(self, session_id: str, after: int, limit: int) -> Conversation:
        with self._lock:
            record = self._records.get(session_id)
        if record is None:
            raise Conflict("this session is not archived")
        if record.transcript and self.transcripts:
            key = self.transcript_key(Session.model_validate_json(record.session).runtime)
            try:
                said = self.transcripts.conversation(session_id, record.transcript, after, limit, key)
            except Unavailable:
                if record.items is None:
                    raise
            else:
                if said.latest_seq > 0 or record.items is None:
                    return said
            # Its agent's store cannot be read or no longer holds it (deleted there): the items kept beside it.
        items = [ConversationItem.model_validate(i) for i in json.loads(record.items or "[]")]
        newer = [i for i in items if i.seq > after]
        page = newer[-limit:] if after == 0 else newer[:limit]
        return Conversation(session_id=session_id, items=page, latest_seq=max((i.seq for i in items), default=0))

    def keep(
        self, session: Session, transcript: str | None, items: list[ConversationItem] | None,
        relaunch: str | None = None,
    ) -> None:  # fmt: skip
        """Keeps an ended session: its view, and its transcript or else its conversation items; `relaunch`,
        what starts it again (`recovery/`)."""
        # Its held messages are not kept: an archived session takes no input, and one resumed runs a new turn of its
        # agent, where text meant for a dialog of the old one would be sent blindly. The owner is told how many.
        if session.held_inputs and session.pending and session.pending.login:
            session = session.model_copy(update={"login_input_notice_id": uuid4().hex})
        elif session.held_inputs:
            session = session.model_copy(update={"held_not_sent": len(session.held_inputs)})
        if session.held_inputs:
            session = session.model_copy(update={"held_inputs": []})
        record = ArchiveRecord(
            session_id=session.id,
            remote_id=session.remote_id,
            session=session.model_dump_json(),
            transcript=transcript,
            # its items: where it has no transcript, or beside one in its agent's store (the caller's choice)
            items=None if items is None else json.dumps([i.model_dump(mode="json") for i in items]),
            archived_at=datetime.now(UTC),
            relaunch=relaunch,
        )
        self.repo.add(record)
        with self._lock:
            self._records[session.id] = record
        if self.on_kept is not None:
            self.on_kept(session.id)  # archived since it was started again: no longer a start to put back

    def take_out(self, session_id: str, started_at: datetime) -> None:
        """Out of Archived because it runs again (`recovery/`): held in `resuming` until proven; what else
        muxtower kept of it stays with it."""
        self.repo.take_out(session_id, started_at)
        with self._lock:
            self._records.pop(session_id, None)

    def put_back(self, record: ArchiveRecord) -> bool:
        """Archived again as it was (its start failed: `recovery/`), unless it was archived again meanwhile (a
        newer record, never replaced); whether it was."""
        with self._lock:
            if record.session_id in self._records or not self.repo.add(record, replace=False):
                return False
            self._records[record.session_id] = record
            return True

    def delete(self, session_id: str) -> None:
        self.repo.delete(session_id)
        if self.deleted is not None:
            self.deleted(session_id)  # what else muxtower kept of it (`tokens/`)
        with self._lock:
            self._records.pop(session_id, None)
