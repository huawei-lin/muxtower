"""Every session, whatever its source: local tmux sessions plus the optional other sources.

The one place that knows which source a session lives in. Routes and the stream ask it; it checks the
session's capabilities and hands the action to the local services or to the owning source, so a client
gets a 409 instead of keys sent to the wrong place.
"""

import builtins
import logging
import threading
import time
from collections.abc import Callable, Hashable, Iterable, Sequence
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from muxtower.agents.home import AgentHome
from muxtower.agents.processes import AgentProcesses
from muxtower.approval.models import Answers, ApprovalResult
from muxtower.approval.service import ApprovalService, send_steps
from muxtower.attachments.ports import Upload
from muxtower.attachments.store import as_pasted
from muxtower.claude_conversation import MAX_ITEMS
from muxtower.errors import Conflict, NotFound, NotSent, Unavailable
from muxtower.runtimes.models import DIALOG, PANEL, AgentState
from muxtower.runtimes.spec import ANSI, Classification, Runtime
from muxtower.sessions.anchors import ProjectAnchors
from muxtower.sessions.archive import SessionArchive
from muxtower.sessions.archived_bridges import archived_owners, bridges_of, duplicate
from muxtower.sessions.decorate import decorate
from muxtower.sessions.file_reading import FileReading
from muxtower.sessions.finding import StoredFinder
from muxtower.sessions.folder_paths import FolderPaths, FolderSpelling
from muxtower.sessions.fresh_start import DEFAULT_MESSAGE, UNDER_WAY, with_role, without_playbook
from muxtower.sessions.held import HeldInput, HeldInputStore, HeldState, held_mark
from muxtower.sessions.images import ImageFile, read_shown
from muxtower.sessions.linking import Linker, NoConversation
from muxtower.sessions.live import ScreenState, active_async_question_id
from muxtower.sessions.marks import SessionMarks
from muxtower.sessions.media_reading import MediaReading
from muxtower.sessions.merged import merged
from muxtower.sessions.models import (
    ActiveTrigger,
    AlsoWriting,
    Conversation,
    ConversationItem,
    FreshStartMessage,
    HeldInputDelivery,
    HeldInputView,
    Session,
    TriggerAsk,
    UnsentInput,
    UpdateSession,
)
from muxtower.sessions.names import AGENT, REMOTE_CONTROL, NameSeen, SessionNames
from muxtower.sessions.naming import AgentName, as_seen, chosen
from muxtower.sessions.owner_marks import OwnerMarks
from muxtower.sessions.ports import (
    ClaudeProcessPort,
    ConversationLookup,
    FreshStarting,
    InlineMediaSource,
    Interruptible,
    PaneInputSource,
    SessionRecord,
    SessionSource,
    SessionSourcePort,
    TurnEndSource,
)
from muxtower.sessions.queued import NO_QUEUE, send_queued
from muxtower.sessions.segments import SessionSegmentStore
from muxtower.sessions.service import SessionService
from muxtower.sessions.shell_prefix import refuse, refuse_slash, session_prefixes
from muxtower.sessions.stitched import resolve_segment_inline, stitched_conversation
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS
from muxtower.sessions.transcripts import Transcripts
from muxtower.sessions.turn_end import after_turn_end
from muxtower.shared.directory import Sharing
from muxtower.slash.service import parse as parse_slash
from muxtower.sources.opencode.actions import ANSWERED_ELSEWHERE
from muxtower.summaries.service import SummaryService
from muxtower.teams.ports import Checkout, TeamRecord
from muxtower.terminal.given_up import GONE, PUSH_SECONDS
from muxtower.terminal.models import Resize, Screen, SendInput
from muxtower.terminal.service import TerminalService
from muxtower.tokens.models import ModelInUse, SessionContext, SessionUsage
from muxtower.tokens.ports import TokenUsageSource

# A session whose agent keeps conversations but this one has none (nothing said yet, or never): the app shows it so.
NO_CONVERSATION_YET = "No conversation yet"
Capability = Literal["screen", "conversation", "resize", "terminate", "rename", "archive", "place"]
WHAT = {
    "screen": "a terminal screen", "conversation": "a structured conversation", "resize": "resizing",
    "terminate": "stopping", "rename": "renaming", "archive": "archiving", "place": "placing",
}  # fmt: skip

SHARED_SECONDS = 5.0  # how old a list `told_list` may give at most
IMAGE_ITEMS = 2000  # how far back in a conversation its images can be read
VERDICT_SLACK = 3.0  # past a runtime's own submit timings (`SubmitConfig`): the capture loop's ticks that check them
DISMISS_POLL_SECONDS = 0.05  # how often to re-read a pane while waiting for a dismissed question to close
DISMISS_WAIT_SECONDS = 2.0  # how long to wait for the prompt box before falling back to held auto-delivery
PICTURES_ONLY = "this session takes pictures only"  # no pane here to paste a file's path into


def _as_listed(session: Session, listed_as: dict[str, str]) -> Session:
    """A fork names its parent's Remote Control id; a parent in tmux here is listed under its own. One
    whose "parent" is a Remote Control session its own agent ran before (the same conversation, resumed
    after a restart with a new bridge) is no fork."""
    parent = listed_as.get(session.fork_of or "")
    if parent == session.id:
        return session.model_copy(update={"fork_of": None, "side_chat": False})
    return session.model_copy(update={"fork_of": parent}) if parent else session


# The names a source gives its sessions, for the rename dialog (`names.py`).
SOURCE_NAMES = {
    SessionSource.REMOTE_CONTROL: REMOTE_CONTROL,
    SessionSource.CODEX: AGENT,  # a Codex thread's name is its agent's own
    SessionSource.CODEX_SHARED: AGENT,
}


logger = logging.getLogger("muxtower.sessions")


PROMPT_STATES = frozenset(
    {AgentState.NEEDS_PERMISSION, AgentState.NEEDS_ANSWER, AgentState.NEEDS_TRUST, AgentState.PLAN_REVIEW}
)


def shown_is_dialog(shown: Classification | None) -> bool:
    """A dialog or the agent's own panel shows: what is typed would land in it (`PANEL`, e.g. a settings search)."""
    return shown is not None and (shown.state in PROMPT_STATES or shown.kind == PANEL)


def at_prompt(session: Session) -> bool:
    """What the session last said: it shows a dialog, or its agent's own panel."""
    return session.state in PROMPT_STATES or bool(session.pending and session.pending.kind == PANEL)


class SessionDirectory(OwnerMarks, Sharing, MediaReading, FileReading):
    def __init__(
        self,
        local: SessionService,
        terminal: TerminalService,
        approvals: ApprovalService,
        sources: list[SessionSourcePort],
        summaries: SummaryService | None = None,
        hub_name: str = "",
        processes: ClaudeProcessPort | None = None,
        marks: SessionMarks | None = None,
        transcripts: Transcripts | None = None,
        archive: SessionArchive | None = None,
        accounts: Callable[[Session], str | None] | None = None,
    ) -> None:
        self.side_chat_clear: Callable[[str], None] | None = None
        self.wake_for_input: Callable[[str], None] | None = None
        self.segments: SessionSegmentStore | None = None
        self.local = local
        self.terminal = terminal
        self.approvals = approvals
        self.sources = sources
        self.summaries = summaries
        self.hub_name = hub_name
        self.processes = processes
        self.marks = marks
        self.transcripts = transcripts
        self.archive_store = archive
        # Set by the app: a never-linked session's conversation, looked for in its agent's store (`finding.py`).
        self.stored_finder: StoredFinder | None = None
        self._media_init()
        self._file_init()
        self.anchors = ProjectAnchors()
        self.folder_paths = FolderPaths()
        self._folder_spelling: FolderSpelling | None = None
        # Each archived session as last listed: from which session (the same object: one is never changed in place),
        # its folders spelled how. Under `_listing`.
        self._archived_spelled: dict[str, tuple[Session, tuple[str | None, ...], Session]] = {}
        self._bridges_noted: set[tuple[str, str]] = set()  # (session, bridge) already kept (`note_remote_ids`)
        self.name_store: SessionNames | None = None  # every name a session went by (`names.py`), set by the app
        self.accounts = accounts  # the account a session here runs as (`agents/accounts.py`)
        self.concierge_id: str | None = None  # set by the concierge service once its session runs
        self.team: Callable[[str], TeamRecord | None] | None = None  # set by the team service: a session's role
        self.checkout: Callable[[str], Checkout] | None = None  # set by the team service: git, per folder here
        self.writing: Callable[[str], list[AlsoWriting]] | None = None  # set by the app: `writes/`
        # Token usage (`tokens/`), set by the app: a session's context now, for its card; its detail, read here.
        self.token_context: Callable[[str], SessionContext | None] | None = None
        self.model_in_use: Callable[[Session], ModelInUse | None] | None = None  # and the model it works with
        self.token_detail: Callable[[Session, str | None], SessionUsage] | None = None
        self.trigger_asks: Callable[[str], list[TriggerAsk]] | None = None  # set by the app: `triggers/`
        self.active_triggers: Callable[[str, str | None, str | None], list[ActiveTrigger]] | None = None
        # set by the app: whether a Remote Control session can be continued in a terminal, and why not now
        self.continuing: Callable[[Session], tuple[bool, str | None]] | None = None
        self.older_fresh_start: Callable[[str], bool] = lambda _: False
        self.fresh_sender: Callable[[str, str | None], None] = lambda _sid, _sender: None
        self.fresh_start_message: Callable[[], str] = lambda: DEFAULT_MESSAGE  # set by the app: the owner's setting
        # The owner said no to a session's prompt, given as it was then (`notify/ended.py`); set by the app.
        self.declined: Callable[[Session], None] = lambda _: None
        # Whether a project has a team playbook (the hub knows); True where it is not known: the line naming
        # read_playbook is then kept, and read_playbook says there is none.
        self.has_playbook: Callable[[str | None], bool] = lambda _: True
        self._held: dict[str, dict[str, HeldInput]] = {}
        self._held_login: set[str] = set()
        self._login_dropped: dict[str, str] = {}
        self._input_locks = [threading.Lock() for _ in range(32)]  # serialize sends and edits for a pane
        self._held_lock = threading.Lock()
        self._clock: Callable[[], float] = time.monotonic
        self._sleep: Callable[[float], None] = time.sleep
        self._dismiss_poll: float = DISMISS_POLL_SECONDS
        self._dismiss_wait: float = DISMISS_WAIT_SECONDS
        # Where held input is kept (`held.py`), set by the app before anything sends (`load_held`); a session's whole
        # state written after each change, one write per session at a time (`_keep_held`), so the last one written is
        # the latest; a lock per stripe of sessions, as `_input_locks`, so one's large pictures hold up no other.
        self.held_store: HeldInputStore | None = None
        self._keeping_locks = [threading.Lock() for _ in range(32)]
        self._kept_held: dict[str, Hashable] = {}  # what each session's last write held (`held_mark`), under its lock
        # A linked pane's held message whose send was tried and failed: said as `Session.unsent` (its Send sends
        # it again, as it was), under `_held_lock`.
        self._linked_unsent: dict[str, tuple[UnsentInput, SendInput]] = {}
        self.listed: Callable[[list[Session]], object] | None = None  # set by the app: told each new list
        self.steer_default: Callable[[], bool] = lambda: False  # set by the app: `[sessions] steer`
        # When a change of the list was last told (`EventBus.told_at`), set by the app; until then `told_list` lists
        # anew.
        self.told_at: Callable[[], float] = lambda: float("inf")
        self._listed: tuple[float, list[Session]] = (float("-inf"), [])  # the latest `list()`, and when it began
        self._listing = threading.RLock()  # one `list()` at a time: those that wait for it take its result
        # The Remote Control sessions the latest `list()` left out as an archived session's (`archived_bridges.py`)
        self.bridges_of_archived: list[Session] = []

    # --- reading ------------------------------------------------------------------------------

    def source_of(self, session_id: str) -> SessionSourcePort | None:
        return next((s for s in self.sources if s.owns(session_id)), None)

    def _decorate(self, session: Session) -> Session:
        session = decorate(session, self)
        # Its Remote Control log's turn end, a node's session too: the hub reads that log.
        source = self.source_of(session.remote_id) if session.remote_id else None
        if session.remote_id and isinstance(source, TurnEndSource):
            session = after_turn_end(session, source.turn_end(session.remote_id))
        if session.node is not None or session.archived_at:
            return session
        held = self.held_views(session.id)
        with self._held_lock:
            notice = self._login_dropped.get(session.id)
        unsent = self.terminal.submits.unsent(session.id)
        if unsent is None:
            with self._held_lock:
                failed = self._linked_unsent.get(session.id)
            unsent = failed[0] if failed else None
        return (
            session.model_copy(update={"held_inputs": held, "login_input_notice_id": notice, "unsent": unsent})
            if held or notice or unsent
            else session
        )

    def held_views(self, session_id: str) -> list[HeldInputView]:
        """Its held messages as the owner sees them (`Session.held_inputs`), as they are now."""
        with self._held_lock:
            return [
                HeldInputView(
                    id=key, delivery=HeldInputDelivery.AUTO if item.deliver_after else HeldInputDelivery.OWNER
                )
                for key, item in self._held.get(session_id, {}).items()
            ]

    def _linked(self, local: Session, record: SessionRecord | None = None) -> Session:
        """A tmux session whose Claude Code also runs Remote Control is listed once (`merged`). `record`: its
        record, when the caller has just read it."""
        source = self.source_of(local.remote_id) if local.remote_id else None
        if source is None or local.remote_id is None:
            return local
        try:
            record = record or self.local.repo.get(local.id)
            live = self.local.live.get(local.id)
            remote = source.get(local.remote_id)
            if self.name_store:
                self.name_store.note(local.id, remote.name, REMOTE_CONTROL)
            title, origin = (live.title, live.title_origin) if live else (None, None)
            origin = as_seen(record, title, origin) if record else origin
            if remote.name and title and remote.name != title:  # named on Remote Control's side, by someone
                title, origin = remote.name, AgentName("user")
            ours = record is not None and chosen(record, title, origin)[1]
            return merged(local, remote, named=ours)
        except NotFound:
            return local

    def _locals(self) -> list[Session]:
        return [self._linked(self.local.view(record), record) for record in self.local.repo.list()]

    def recent(self, max_age: float) -> list[Session]:
        """The latest `list()` when it is younger than `max_age` seconds (the stream lists at every change),
        else a new one: for those that look on their own schedule and can take one a little old."""
        at, found = self._listed
        return found[:] if time.monotonic() - at < max_age else self.list()

    def told_list(self) -> list[Session]:
        """For the hub's own looks after a change: the latest `list()` when it began after the last change anyone was
        told of (`told_at`: a change is made, then told), so that change is in it, and it is not older than
        SHARED_SECONDS (some changes are told nobody); else a new one."""
        told = self.told_at()
        with self._listing:
            began, found = self._listed
            if began > told and time.monotonic() - began < SHARED_SECONDS:
                return found[:]
        return self.list()

    def list(self) -> list[Session]:
        """Every session once: one reported by two sources (a Remote Control session a node reports
        too) is listed from the one that owns it (`source_of`), and one merged into another entry (a
        tmux pane that also runs Remote Control, here or on a node) under that entry.

        Every client's stream asks at every change, at once: one list is made at a time, and one begun
        after a caller asked is that caller's answer too (it read everything after the change)."""
        asked = time.monotonic()
        with self._listing:
            began, found = self._listed
            if began <= asked:
                began = time.monotonic()
                found = self._list()
                self._listed = (began, found)
                if self.listed is not None:
                    try:
                        self.listed(found)
                    except Exception:  # what is told of a list never keeps it from being listed
                        logger.exception("telling of a new list failed")
        return found[:]

    def _list(self) -> builtins.list[Session]:
        listed = [(source, v) for source in self.sources for v in source.views()]
        remote_ids = self.local.repo.remote_ids()
        kept_ids = self.archive_store.ids() if self.archive_store else set()
        linked = bridges_of(remote_ids, archived_owners(kept_ids, (v for _, v in listed)))
        self.bridges_of_archived = [v for source, v in listed if v.id in linked and self.source_of(v.id) is source]
        if self.archive_store:
            self.archive_store.revive(v for _, v in listed if v.id not in linked)
        ended = (self.archive_store.ended() if self.archive_store else set()) | set(linked)
        locals_ = [s for s in self._locals() if s.id not in ended]
        remotes = [(source, v) for source, v in listed if v.id not in ended]
        # Remote Control sessions a live session's agent ran before (`note_remote_ids`) are folded into it,
        # here or on a node.
        owners = {s.id for s in locals_} | {v.id for _, v in remotes if v.node is not None}
        formers = {r: sid for r, sid in remote_ids.items() if sid in owners}
        merged_into = {s.remote_id for s in locals_ if s.remote_id} | {v.remote_id for _, v in remotes if v.remote_id}
        merged_into |= set(formers)
        kept = [v for source, v in remotes if v.id not in merged_into and self.source_of(v.id) is source]
        if self.name_store:
            for v in kept:
                if v.node is None and v.source in SOURCE_NAMES:
                    self.name_store.note(v.id, v.name, SOURCE_NAMES[v.source])
        archived = self._archived_listed(linked, {v.id: v for _, v in listed if v.archived_at})
        listed_as = formers | {s.remote_id: s.id for s in locals_ if s.remote_id}
        decorated = [self._decorate(_as_listed(s, listed_as)) for s in locals_ + kept]
        archived = [_as_listed(self._continuable(s), listed_as) for s in archived]
        spelling = self.folder_paths.choose(s.cwd for s in decorated + archived if self.owns_folder(s))
        self._folder_spelling = spelling
        live = self.anchors.apply(self._folder_paths(s, spelling) for s in decorated)
        self._note_bridges(live)
        return live + self._spell_archived(archived, spelling)

    def _spell_archived(self, archived: builtins.list[Session], spelling: FolderSpelling) -> builtins.list[Session]:
        """`_folder_paths` of each, the result of the last listing where nothing it depends on changed."""
        spelled: dict[str, str] = {}
        kept: dict[str, tuple[Session, tuple[str | None, ...], Session]] = {}
        for s in archived:
            folders = spelling.of(s, spelled) if self.owns_folder(s) else ()
            was = self._archived_spelled.get(s.id)
            if was is not None and was[0] is s and was[1] == folders:
                kept[s.id] = was
            else:
                kept[s.id] = (s, folders, self._folder_paths(s, spelling))
        self._archived_spelled = kept
        return [kept[s.id][2] for s in archived]

    def _archived_listed(self, linked: dict[str, str], node_archived: dict[str, Session]) -> builtins.list[Session]:
        """Under Archived: all but a bridge archived on its own that duplicates its archived session's entry."""
        if not self.archive_store:
            return []
        store = self.archive_store

        def shown(s: Session) -> bool:
            owner_id = linked.get(s.id)
            record = store.record(s.id)
            if owner_id is None or record is None:
                return True
            owner = store.get(owner_id) or node_archived.get(owner_id)
            return not duplicate(s, record, owner, store.record(owner_id))

        return [s for s in store.views() if shown(s)]

    def _continuable(self, archived: Session) -> Session:
        """An archived Remote Control session whose Continue in terminal closed it but did not start it: offered
        again (Retry), from its archived entry."""
        if not self.continuing or archived.source != SessionSource.REMOTE_CONTROL:
            return archived
        offered, why = self.continuing(archived)
        if not offered:
            return archived
        caps = archived.capabilities.model_copy(update={"continue_terminal": True})
        return archived.model_copy(update={"capabilities": caps, "continue_blocked": why})

    def owns_folder(self, s: Session) -> bool:
        # A node's on_host refers to its own machine. Placement can name another filesystem.
        placed = s.placement.machine if s.placement else None
        return s.node is None and s.on_host and (not placed or placed == self.hub_name)

    def _folder_paths(self, s: Session, spelling: FolderSpelling | None = None) -> Session:
        if not self.owns_folder(s):
            return s
        return (spelling or self.folder_paths.choose([s.cwd])).session(s)

    def _note_bridges(self, live: Iterable[Session]) -> None:
        """Every session's Remote Control session, kept as its for good (a node's too: the hub lists them),
        so that once it has ended, its bridge goes with it (`ended_bridges.py`) instead of staying on its own. A
        linked pane's `remote_id` is its agent's own conversation (`remote_control` false), never noted here."""
        new = [
            (s.id, s.remote_id)
            for s in live
            if s.remote_id
            and s.capabilities.remote_control is not False
            and (s.id, s.remote_id) not in self._bridges_noted
        ]
        for session_id, remote_id in new:
            self.local.repo.note_remote_ids(session_id, [remote_id])
            self._bridges_noted.add((session_id, remote_id))

    def get(self, session_id: str) -> Session:
        found = self._get(session_id)
        found = self._folder_paths(found, self._folder_spelling)
        if found.fork_of:
            formers = self.local.repo.remote_ids()
            found = _as_listed(found, formers | {s.remote_id: s.id for s in self.local.list() if s.remote_id})
        return found

    def _get(self, session_id: str) -> Session:
        if self.archive_store and (archived := self.archive_store.get(session_id)):
            return self._continuable(archived)  # its own entry first, a bridge archived on its own too
        if self.archive_store:
            # The Remote Control session of a session archived here: that one (`archived_bridges.py`).
            owner = self.local.repo.remote_ids().get(session_id)
            if owner and owner != session_id and self.archive_store.record(owner):
                return self._get(owner)
        source = self.source_of(session_id)
        if source is None:
            try:
                return self._decorate(self._linked(self.local.get(session_id)))
            except NotFound:
                # A Remote Control session no longer listed that another session took on (Continue in
                # terminal, a former bridge): that one.
                owner = self.local.repo.remote_ids().get(session_id)
                if not owner or owner == session_id:
                    raise
                return self._get(owner)
        # A remote id whose agent also runs in tmux here answers with the one merged entry.
        owner = self.local.repo.remote_ids().get(session_id)  # one its agent ran before: that session now
        merged = next((s for s in self._locals() if s.remote_id == session_id or s.id == owner), None)
        if merged is None and owner is not None and owner != session_id:  # a node's session: that one
            home = self.source_of(owner)
            if home is not None and home is not source:
                try:
                    merged = home.get(owner)
                except NotFound:
                    merged = None  # gone from its node: the bridge on its own
        return self._decorate(merged or source.get(session_id))

    def live(self, session_id: str) -> Session:
        """Its view from the source that lists it, as listed (decorated), never its archived entry (which `get`
        answers first). NotFound: no source lists it. Only Continue in terminal's between-turns gate reads it
        (`continuing/`); everything else asks `get`."""
        source = self.source_of(session_id)
        if source is None:
            raise NotFound(f"unknown session {session_id}")
        return self._decorate(source.get(session_id))

    def find(self, session_id: str) -> Session | None:
        try:
            return self.get(session_id)
        except NotFound:
            return None

    def require(self, session_id: str, capability: Capability) -> Session:
        session = self.get(session_id)
        if not getattr(session.capabilities, capability):
            if capability == "conversation" and self._has_conversations(session):
                raise Conflict(NO_CONVERSATION_YET)
            raise Conflict(f"{WHAT[capability]} is not available for this session")
        return session

    def _has_conversations(self, session: Session) -> bool:
        """Its runtime keeps conversations (it names a transcript format, or runs its own server), so having none is
        "none yet"."""
        runtime = self.local.runtimes.get(session.runtime)
        return self.local.transcript_key(session.runtime) is not None or bool(runtime and runtime.config.server)

    def replied(self, session_id: str) -> tuple[str, float] | None:
        """The latest reply a turn end here came with, and when; None for a session whose turn ends are not reported
        here (a node's, Remote Control's own, one without hooks)."""
        return self.local.live_of(session_id).replied if self.local.repo.get(session_id) else None

    def names(self, session_id: str) -> Sequence[NameSeen]:
        """Blocking. Its other names, latest first (`names.py`); its past ones read from its transcript once."""
        session = self.get(session_id)
        if self.name_store is None:
            return []
        transcript, key = self.local.transcript_of(session.id), self.local.transcript_key(session.runtime)
        self.name_store.backfill(session.id, transcript, key)
        return self.name_store.offered(session.id, session.name)

    def token_usage(self, session_id: str, zone: str | None = None) -> SessionUsage:
        """Blocking. Its token usage in detail: read on its node for a node's session (`zone`: the days' time zone,
        IANA; none: the owner's). NotFound when none is read for it."""
        session = self.get(session_id)
        if isinstance(source := self.source_of(session_id), TokenUsageSource):
            return source.session_usage(session_id, zone).model_copy(update={"session_id": session_id})
        if self.token_detail is None or source is not None:
            raise NotFound("no token usage is read for this session")
        return self.token_detail(session, zone)

    def _segmented_live_sources(
        self, session: Session
    ) -> tuple[str | None, Callable[[], builtins.list[ConversationItem]] | None]:
        """Returns `(live_path, live_reader)` for the active segment of a multi-segment session."""
        if session.archived_at:
            record = self.archive_store.record(session.id) if self.archive_store else None
            return (record.transcript if record else None), None
        if self.source_of(session.id) is not None:
            return None, None
        if session.pane_stopped:
            kept = self.interrupted_transcript(session.id) or self.stored_locator(session.id, session.runtime)
            return kept, None
        path = self.local.transcript_of(session.id)
        linker = self.local.linker
        if not path and linker is not None and linker.offers_conversation(session.id):

            def _read_linked() -> builtins.list[ConversationItem]:
                said = linker.conversation(session.id, 0, MAX_ITEMS)
                return said.items if said is not None else []

            return None, _read_linked
        return path, None

    def conversation(
        self, session_id: str, after: int, limit: int, around: int | None = None, before: int | None = None
    ) -> Conversation:
        """From the transcript of the Claude Code in the session's pane (the whole history, also for one that
        runs Remote Control), else from the session's source. `around`: the items from that seq on, read
        where they are (a search led there): a transcript's, else as `after`. `before`: the latest `limit` before
        that seq, in the latest's numbering."""
        session = self.require(session_id, "conversation")
        if self.segments is not None and self.source_of(session_id) is None:
            segs = self.segments.list(session_id)
            if segs:
                live_path, live_reader = self._segmented_live_sources(session)
                return stitched_conversation(
                    session_id,
                    segs,
                    after=after,
                    limit=limit,
                    around=around,
                    before=before,
                    live_path=live_path,
                    live_reader=live_reader,
                    transcripts=self.transcripts,
                )
        if before is not None:
            return self._before(session, before, limit)
        if session.archived_at and self.archive_store:
            record = self.archive_store.record(session_id)
            if around is not None and record and record.transcript and self.transcripts:
                key = self.local.transcript_key(session.runtime)
                return self.transcripts.window(session_id, record.transcript, around, limit, key)
            return self.archive_store.conversation(session_id, around - 1 if around else after, limit)
        if session.pane_stopped and self.source_of(session_id) is None:
            # Its agent not running: read from where its conversation is kept, as an archived one's.
            kept = self.interrupted_transcript(session_id) or self.stored_locator(session_id, session.runtime)
            if kept is None or self.transcripts is None:
                raise Unavailable("its conversation cannot be found here (its transcript or history is gone)")
            key = self.local.transcript_key(session.runtime)
            if around is not None:
                return self.transcripts.window(session_id, kept, around, limit, key)
            return self.transcripts.conversation(session_id, kept, after, limit, key)
        path = self.local.transcript_of(session_id) if self.source_of(session_id) is None else None
        linker = self.local.linker if self.source_of(session_id) is None else None
        if not path and linker is not None and (said := linker.conversation(session_id, after, limit)) is not None:
            return said  # its agent's own server's (a linked pane): `around` is as `after` there
        if not path and linker is not None and linker.offers_conversation(session_id):
            # Its agent has no session yet (a fresh TUI: OpenCode makes one at the first message): none yet, empty.
            return Conversation(session_id=session_id, items=[], latest_seq=0)
        if path and self.transcripts:
            key = self.local.transcript_key(session.runtime)
            if around is not None:
                return self.transcripts.window(session_id, path, around, limit, key)
            return self.transcripts.conversation(session_id, path, after, limit, key)
        if around is not None:
            after = around - 1
        remote_id = session.remote_id or session_id
        if source := self.source_of(remote_id):
            return source.conversation(remote_id, after, limit).model_copy(update={"session_id": session_id})
        raise Conflict("this session has no conversation to read")

    def _before(self, session: Session, before: int, limit: int) -> Conversation:
        """Read further back in its transcript than the latest reach; where it has none, what is held of it."""
        path = self._transcript_of(session)
        if path is None and session.interrupted_at and self.source_of(session.id) is None:
            path = self.interrupted_transcript(session.id) or self.stored_locator(session.id, session.runtime)
        if path and self.transcripts:
            key = self.local.transcript_key(session.runtime)
            return self.transcripts.earlier(session.id, path, before, limit, key)
        said = self.conversation(session.id, 0, MAX_ITEMS)
        return said.model_copy(update={"items": [i for i in said.items if i.seq < before][-limit:]})

    def image(self, session_id: str, path: str) -> ImageFile:
        """An image its conversation shows, read here if the session runs here (`sessions/images.py`)."""
        return read_shown(path, self.conversation(session_id, 0, IMAGE_ITEMS).items, self.get(session_id).on_host)

    def _transcript_of(self, session: Session) -> str | None:
        """The transcript its conversation is read from (a pane's, or an archived session's), if any."""
        if session.archived_at and self.archive_store:
            record = self.archive_store.record(session.id)
            return record.transcript if record else None
        return self.local.transcript_of(session.id) if self.source_of(session.id) is None else None

    def _shown_earlier(self, session_id: str, written: str) -> bool:
        session = self.get(session_id)
        if self.segments is not None and self.transcripts and (segs := self.segments.list(session_id)):
            live_path = self._transcript_of(session)
            for seg in segs:
                seg_path = live_path if (seg.end_seq is None and live_path) else seg.transcript_path
                if seg_path and self.transcripts.shows(seg_path, written, seg.transcript_key):
                    return True
            return False
        path = self._transcript_of(session)
        key = self.local.transcript_key(session.runtime)
        return bool(path and self.transcripts and self.transcripts.shows(path, written, key))

    def _linked_earlier(self, session_id: str, target: str) -> bool:
        session = self.get(session_id)
        if self.segments is not None and self.transcripts and (segs := self.segments.list(session_id)):
            live_path = self._transcript_of(session)
            for seg in segs:
                seg_path = live_path if (seg.end_seq is None and live_path) else seg.transcript_path
                if seg_path and self.transcripts.links(seg_path, target, seg.transcript_key):
                    return True
            return False
        path = self._transcript_of(session)
        key = self.local.transcript_key(session.runtime)
        return bool(path and self.transcripts and self.transcripts.links(path, target, key))

    def _inline_version(self, session_id: str) -> object:
        session = self.require(session_id, "conversation")
        path = self._transcript_of(session)
        if path and self.transcripts:
            return self.transcripts.version(path, self.local.transcript_key(session.runtime))
        return session.runtime, session.remote_id

    def _inline_data(self, session_id: str, seq: int, index: int, inline_id: str | None = None) -> str:
        """The base64 of an image inside a tool's result, read again where the conversation is: its transcript (a
        pane's, or an archived session's), else its source's log (Remote Control)."""
        session = self.require(session_id, "conversation")
        if self.segments is not None and self.transcripts and (segs := self.segments.list(session_id)):
            seg, seg_path, local_seq = resolve_segment_inline(segs, seq, self._transcript_of(session))
            return self.transcripts.inline(seg_path, local_seq, index, seg.transcript_key, inline_id)
        path = self._transcript_of(session)
        if path and self.transcripts:
            return self.transcripts.inline(path, seq, index, self.local.transcript_key(session.runtime), inline_id)
        if inline_id is not None:
            raise NotFound("the conversation shows no such image")
        linker = self.local.linker
        if linker is not None and (data := linker.image(session_id, seq, index)) is not None:
            return data  # a linked pane's, from its server's conversation
        remote_id = session.remote_id or session_id
        source = self.source_of(remote_id)
        if isinstance(source, InlineMediaSource):
            return source.inline(remote_id, seq, index)
        raise NotFound("the conversation shows no such image")

    def transcript_paths(self) -> dict[str, str]:
        """Local sessions and the transcript their conversation is read from."""
        sessions = (s for s in self.local.list() if s.capabilities.conversation)  # none while its thread is unknown
        return {s.id: path for s in sessions if (path := self.local.transcript_of(s.id))}

    def screen(self, session_id: str, history: int) -> Screen:
        self.require(session_id, "screen")
        return self.terminal.screen(session_id, history)

    def watch_screen(self, session_id: str, history: int, watching: bool) -> None:
        """A client starts or stops watching a screen (the stream, on the event loop: never blocks)."""
        if watching:
            self.terminal.monitor.add_viewer(session_id, history)
        else:
            self.terminal.monitor.remove_viewer(session_id, history)

    # --- actions ------------------------------------------------------------------------------

    def update(self, session_id: str, patch: UpdateSession) -> Session:
        if self.source_of(session_id) is not None:  # no source offers either today
            raise Conflict("renaming and auto-approve are not available for this session")
        return self.local.update(session_id, patch)  # checks the runtime for auto-approve

    def terminate(self, session_id: str) -> None:
        """Stops it; an archived session is deleted from the archive instead."""
        if self.archive_store and self.archive_store.get(session_id):
            self.archive_store.delete(session_id)
            if self.segments is not None:
                self.segments.delete_session(session_id)
            if self.side_chat_clear:
                self.side_chat_clear(session_id)
            self.forget_input(session_id)
            return
        if self.source_of(session_id) is not None:
            self.require(session_id, "terminate")  # no source stops sessions yet
        self.local.terminate(session_id)  # explains itself for sessions muxtower did not start

    def resize(self, session_id: str, body: Resize) -> None:
        self.require(session_id, "resize")
        logger.info("session %s: fitted to %sx%s", session_id, body.cols, body.rows)  # a fit that bounces shows here
        self.terminal.resize(session_id, body)

    def release_size(self, session_id: str) -> None:
        if self.get(session_id).capabilities.resize:  # nothing to give back otherwise
            self.terminal.release(session_id)

    def send_input(self, session_id: str, body: SendInput, *, fresh_start: bool = False, push: bool = False) -> None:
        """`fresh_start`: typed by a fresh start of it (`sessions/fresh_start.py`), the one thing typed meanwhile.
        `push`: not the owner's own (`TerminalService.send`)."""
        self._send_input(session_id, body, fresh_start=fresh_start, push=push)

    def _send_input(
        self,
        session_id: str,
        body: SendInput,
        *,
        fresh_start: bool = False,
        push: bool = False,
        prefer_pane: bool = False,
    ) -> None:
        if not fresh_start and (starts := self.local.fresh_starts) is not None and starts.phase(session_id):
            raise Conflict(UNDER_WAY)
        session = self.get(session_id)
        if session.archived_at:
            raise Conflict("this session is archived")
        if session.offline:  # its agent is not running (a Remote Control CLI ended): nobody would read it
            where = f" on {session.machine}" if session.machine else ""
            raise Conflict(f"its agent is not running{where}: it takes nothing until it runs again")
        keys = session.capabilities.keys
        if body.key is not None and keys and body.key not in keys:
            raise Conflict(f"this session takes only these keys: {', '.join(keys)}")
        source = self.source_of(session_id)
        if body.images and not session.capabilities.images:
            raise Conflict("this session takes no images")
        if body.attachments and source is not None:
            raise Conflict(PICTURES_ONLY)
        remote = self.source_of(session.remote_id) if session.remote_id else None
        linker = self._linker(session_id) if source is None and body.text is not None else None
        if linker is not None and body.text is not None and self._slash_via_terminal(session.runtime, body.text):
            # Its TUI runs its own commands (`slash_via_terminal`): typed in. Not awaited as a turn (/model,
            # /sessions start none). Messages after it are typed too until its server shows activity: it may
            # have switched session (/new, /sessions) without a word to the server.
            self.terminal.send(session_id, body, push)
            linker.typed_slash(session_id)
        elif (
            linker is not None
            and body.text is not None
            and (not linker.has_conversation(session_id) or linker.via_terminal(session_id))
        ):
            # A fresh TUI shows no session of its agent's yet: the first message is typed in, as into any pane,
            # and the TUI starts the session it shows (its link then hears of it). Not made over the API: that
            # session would not be the one the TUI shows, and showing it would mean driving the TUI's controls.
            # So too after a slash command, until its server says which session works (`via_terminal`).
            self.terminal.send(session_id, body, push)
            linker.typed(session_id)
        elif linker is not None and body.text is not None:
            # A pane linked to its agent's own server: the message goes to the session it shows, whole.
            files = self.terminal.attachments.paths(session_id, body.attachments)
            linker.prompt(session_id, "".join(as_pasted(path) for path in files) + body.text, body.images)
        elif (
            source is None
            and remote is not None
            and body.text is not None
            and session.capabilities.linked_thread
            and not prefer_pane
        ):
            # A pane that is also a thread of its agent's shared server (Codex's app-server): the message goes
            # to the thread, whole (its files' paths ahead of the words).
            files = self.terminal.attachments.paths(session_id, body.attachments)
            text = "".join(as_pasted(path) for path in files) + body.text
            remote.send_text(session.remote_id or "", text, body.images)
        elif source is None:
            # A session in tmux here: typed (or pasted) into its pane. A Claude Code one also on Remote Control
            # included: sent over Remote Control, Claude Code (2.1.3xx) takes a message for one from another
            # Claude session, asks the owner to approve it, and tells the agent it is not from its user.
            self.terminal.send(session_id, body, push)
        elif body.text is not None:
            source.send_text(session_id, body.text, body.images)  # a message is sent whole; `enter` is implied
        elif body.key is not None:
            source.send_key(session_id, body.key)

    def refuse_unowned_text(self, session: Session, text: str) -> None:
        """For text from anyone but the owner (`sessions/shell_prefix.py`): Conflict when a line of it would start
        with one of the session's shell prefixes (and so run as a shell command there), or when it would start a slash
        command its runtime does not let agents send (`refuse_slash`)."""
        runtime = self.local.runtimes.get(session.runtime)
        where = f"{session.name} ({session.id})"
        refuse(text, session_prefixes(session, runtime), where)
        refuse_slash(text, runtime, where)

    def _slash_via_terminal(self, runtime: str, text: str) -> bool:
        found = self.local.runtimes.get(runtime)
        return bool(found and found.config.slash_via_terminal) and parse_slash(text) is not None

    def interrupted_transcript(self, session_id: str) -> str | None:
        """An agent not running (its session interrupted): its transcript file, found by the conversation's own id
        (its account's home, else the daemon's), if it is here."""
        record = self.local.repo.get(session_id)
        if not isinstance(self.processes, ConversationLookup) or record is None or not record.agent_id:
            return None
        if isinstance(self.processes, AgentProcesses) and (scope := self.processes.scoped.get(record.runtime)):
            if record.account is not None or not scope.matches_home(record.launch_home):
                return None
            return scope.transcript_for(record.agent_id)
        if record.account is not None:
            readers = self.local.account_readers
            home = AgentHome(record.account.runtime, record.account.root)
            return readers.transcript(home, record.agent_id) if readers else None
        found: str | None = self.processes.transcript_for(record.agent_id)
        return found

    def stored_locator(self, session_id: str, runtime: str) -> str | None:
        """Where an agent that keeps its conversations in its own store (OpenCode's database) keeps this one: by the
        agent's id of it (`SessionRecord.agent_id`, which its link set), else found in its store (`finding.py`). None:
        not such an agent, or not there."""
        kind = TRANSCRIPT_FORMATS.get(self.local.transcript_key(runtime) or "")
        record = self.local.repo.get(session_id)
        if kind is None or kind.locate is None or record is None:
            return None
        agent = record.agent_id
        if not agent and self.stored_finder is not None:  # never linked: looked for by its folder and time
            agent = self.stored_finder.of(record)
        return kind.locate(agent) if agent else None

    def upload(self, session_id: str, name: str, media_type: str) -> Upload:
        """A file for a message to this session, saved here (`attachments/`): only for one in a pane here."""
        session = self.get(session_id)
        if session.archived_at:
            raise Conflict("this session is archived")
        if self.source_of(session_id) is not None:
            raise Conflict(PICTURES_ONLY)
        return self.terminal.attachments.begin(session_id, name, media_type)

    def _dialog_runtime(self, session: Session) -> Runtime | None:
        runtime = self.local.runtimes.get(session.runtime)
        if session.capabilities.screen and runtime and runtime.has_dialogs:
            return runtime
        return None

    def _at_prompt(self, session: Session) -> bool:
        runtime = self._dialog_runtime(session)
        return bool(runtime and runtime.holds_input(session.matched_rule) and at_prompt(session))

    def typed_mark(self) -> int:
        """Before a send whose sender must know it went: `sent_after` then looks at that message only."""
        return self.terminal.submits.mark()

    def typed_id(self, session_id: str) -> str | None:
        """What this thread typed last into this pane, by its id (`SubmitChecks.proved` says it when it went late)."""
        return self.terminal.submits.typed_id(session_id)

    def longest_verdict(self) -> float:
        """Seconds a message can take from a send to its verdict (`sent_after`), whatever its runtime, one left there
        before it sent first."""
        waits = [r.config.submit.verdict_after for r in self.local.runtimes.values() if r.config.submit]
        return max(waits, default=0.0) + PUSH_SECONDS + VERDICT_SLACK

    def sent_after(self, session_id: str, mark: int) -> bool | None:
        """Blocking, a few seconds at most. Whether what was typed into this pane since `mark` went: False when
        it stayed in the input box, its Enter not taken (`Session.unsent`); None when that cannot be told (another
        source's, a node's, or no verdict in time). Never called under the pane's input lock."""
        if self.source_of(session_id) is not None:
            return None
        try:
            record = self.local.record(session_id)
        except NotFound:
            return None
        runtime = self.local.runtime_of(record)
        config = runtime.config.submit if runtime else None
        if config is None:
            return True
        wait = config.verdict_after + VERDICT_SLACK
        return self.terminal.submits.outcome(session_id, mark, wait)

    def send_if_no_dialog(self, session_id: str, body: SendInput) -> bool:
        """Send a teammate's message only after checking the pane under the same lock as owner input. A sleeping
        session is woken for it first, as for the owner's (raises when it cannot be: nothing is sent)."""
        with self._input_lock(session_id):
            if self.wake_for_input and body.text is not None and body.enter:
                self.wake_for_input(session_id)
            if self._linker(session_id) is not None and (
                self.get(session_id).state != AgentState.IDLE or not self._takes_message(session_id)
            ):
                return False  # a linked session takes a message only between turns (`_send_or_hold_linked`)
            if self.get(session_id).needs_attention or shown_is_dialog(self._input_screen(session_id, required=True)):
                return False
            self.send_input(session_id, body, push=True)
            return True

    def _input_screen(self, session_id: str, *, required: bool = False) -> Classification | None:
        if self.source_of(session_id) is not None:
            return None
        try:
            record = self.local.record(session_id)
        except NotFound:
            return None
        runtime = self.local.runtime_of(record)
        if runtime is None or not runtime.has_dialogs:
            return None
        screen = self.local.tmux.capture(record.pane)
        if screen is None and required:
            raise Conflict("the terminal screen could not be checked")
        shown = runtime.classify(screen) if screen is not None else None
        if shown_is_dialog(shown):
            assert shown is not None
            if shown.login:
                self._mark_login(session_id)
            elif not shown.deliver_after:
                self._require_owner(session_id)
        return shown

    def accept_suggestion(self, session_id: str, text: str) -> None:
        """Send the prompt its agent suggests (`Session.suggestion`), as it is: read again from its screen
        first, still that one, its input line still empty and no dialog up; else nothing is sent."""
        if (source := self.source_of(session_id)) is not None:
            if not isinstance(source, PaneInputSource):
                raise Conflict("this session has no suggested prompt to send")
            source.accept_suggestion(session_id, text)
            return
        record = self.local.record(session_id)
        runtime = self.local.runtime_of(record)
        said = runtime.config.suggestion if runtime else None
        if runtime is None or said is None:
            raise Conflict("this agent suggests no prompts")
        session = self.get(session_id)
        if session.state not in (AgentState.IDLE, AgentState.UNKNOWN) and not (
            session.state == AgentState.BUSY and session.background_tasks
        ):
            raise Conflict("it is not waiting at its prompt")
        ansi = self.local.tmux.capture(record.pane, ansi=True) or ""
        shown = runtime.classify(ANSI.sub("", ansi))
        if shown_is_dialog(shown):
            raise Conflict("it is showing a dialog")
        if shown.state == AgentState.BUSY:
            raise Conflict("it is not waiting at its prompt")
        if runtime.suggestion_of(ansi) != text.strip():
            raise Conflict("that suggestion is no longer there")
        for step in said.accept:
            if step.key:
                self.local.tmux.send_key(record.pane, step.key)
            elif step.text:
                self.local.tmux.send_text(record.pane, step.text)
        self._clear_login_notice(session_id)
        self.terminal.monitor.wake()

    def send_now(self, session_id: str) -> None:
        """Send in at once what waits in its agent's queue (`Session.queue`): see `queued.py`."""
        if (source := self.source_of(session_id)) is not None:
            if not isinstance(source, PaneInputSource):
                raise Conflict(NO_QUEUE)
            source.send_now(session_id)
            return
        send_queued(self.local, self.local.record(session_id), self.get(session_id).state)
        self.terminal.monitor.wake()

    def resolve_unsent(self, session_id: str, unsent_id: str, *, send: bool) -> None:
        """The owner's answer to a message typed but not sent (`Session.unsent`): Send presses Enter alone, after
        reading the input box again; otherwise it is let be (`terminal/submit.py`)."""
        if (source := self.source_of(session_id)) is not None:
            if not isinstance(source, PaneInputSource):
                raise NotFound(GONE)
            source.resolve_unsent(session_id, unsent_id, send=send)
            return
        with self._held_lock:
            failed = self._linked_unsent.get(session_id)
            if failed is not None and failed[0].id == unsent_id:
                del self._linked_unsent[session_id]
        if failed is not None and failed[0].id == unsent_id:  # a linked pane's: sent again (it may have gone)
            self._keep_held(session_id)
            self.terminal.monitor.sessions_changed()
            if send:
                self.send_or_hold(session_id, failed[1])
            return
        with self._input_lock(session_id):
            self.terminal.submits.resolve(session_id, unsent_id, send=send)
        self.terminal.monitor.wake()

    def input_lock(self, session_id: str) -> threading.Lock:
        """What every send and edit of a pane's input goes under (the typed-message check too)."""
        return self._input_lock(session_id)

    def _input_lock(self, session_id: str) -> threading.Lock:
        return self._input_locks[hash(session_id) % len(self._input_locks)]

    def _with_steer_default(self, body: SendInput) -> SendInput:
        if body.text is not None and body.enter and body.steer is None:
            return body.model_copy(update={"steer": self.steer_default()})
        return body

    @staticmethod
    def _is_dismissible_source_question(session: Session) -> bool:
        """A non-pane source (or linked server) waiting on an agent question, never a login/text/dialog prompt."""
        pending = session.pending
        return bool(
            session.state == AgentState.NEEDS_ANSWER
            and pending is not None
            and not pending.login
            and not pending.takes_text
            and pending.kind not in (DIALOG, PANEL)
        )

    @staticmethod
    def _is_dismissible_pane_question(session: Session, shown: Classification | None) -> bool:
        """A pane showing an agent question the owner may skip by sending a message instead."""
        if (
            shown is None
            or shown.above_prompt
            or not shown_is_dialog(shown)
            or shown.login
            or shown.takes_text
            or shown.kind == PANEL
        ):
            return False
        if session.pending and (session.pending.login or session.pending.takes_text):
            return False
        if shown.dismiss_on_input:
            return True
        return bool(session.state == AgentState.NEEDS_ANSWER and session.pending and session.pending.questions)

    def _wait_question_dismissed(
        self, session_id: str, runtime: Runtime, shown: Classification
    ) -> tuple[bool, Classification | None]:
        """Polls the pane until the dismissed question leaves and the prompt box shows (confirmed on two reads
        so a mid-redraw frame or follow-up dialog is never typed into)."""
        record = self.local.record(session_id)
        deadline = self._clock() + self._dismiss_wait
        max_polls = max(2, int(self._dismiss_wait / self._dismiss_poll) + 2) if self._dismiss_poll > 0 else 2
        ready = False
        current: Classification | None = shown
        for _ in range(max_polls):
            screen = self.local.tmux.capture(record.pane)
            if screen is None:
                return False, None
            current = runtime.classify(screen)
            if current.login:
                self._mark_login(session_id)
                return False, current
            if not shown_is_dialog(current) and not current.box_missing:
                if ready:
                    return True, current
                ready = True
            else:
                ready = False
            if self._clock() >= deadline:
                return False, current
            self._sleep(self._dismiss_poll)
        return False, current

    def _dismiss_pane_question(
        self, session_id: str, session: Session, runtime: Runtime, shown: Classification
    ) -> tuple[bool, bool, Classification | None]:
        """Dismisses an on-screen agent question so owner input can be sent instead.
        Returns `(dismissed, prefer_pane, latest_classification)`."""
        with self._held_lock:
            if session_id in self._held_login:
                return False, False, shown
        dismissed_at = time.monotonic()
        remote = self.source_of(session.remote_id) if session.remote_id else None
        if session.capabilities.linked_thread and remote is not None and session.remote_id:
            try:
                remote.deny(session.remote_id)
            except Conflict:
                pass
            else:
                self.terminal.monitor.wake()
                dismissed, after = self._wait_question_dismissed(session_id, runtime, shown)
                if dismissed:
                    self.local.clear_question_hook(session_id, before=dismissed_at)
                return dismissed, False, after
        steps = runtime.deny_keys(shown.rule)
        if not steps:
            return False, False, shown
        record = self.local.record(session_id)
        send_steps(self.local.tmux, record.pane, steps)
        self.terminal.monitor.wake()
        dismissed, after = self._wait_question_dismissed(session_id, runtime, shown)
        if dismissed:
            self.local.clear_question_hook(session_id, before=dismissed_at)
        return dismissed, True, after

    def send_or_hold(self, session_id: str, body: SendInput) -> bool:
        """The owner's text goes straight into a focused field, dismisses an agent question so the text can be
        sent instead, or waits through any other choice dialog.

        With no dialog and only messages waiting for the owner held, new text goes in at once, ahead of them.
        The owner decides what to do with those held messages.
        """
        body = self._with_steer_default(body)
        with self._input_lock(session_id):
            if self.wake_for_input and body.text is not None and body.enter and body.dialog_rule is None:
                self.wake_for_input(session_id)
            shown: Classification | None = None
            if body.text is not None and self._linker(session_id) is not None:
                return self._send_or_hold_linked(session_id, body)
            prefer_pane = False
            if body.text is not None:
                session = self.get(session_id)
                if session.archived_at:
                    raise Conflict("this session is archived")
                shown = self._input_screen(session_id, required=True)
                if session.pending and session.pending.login:
                    self._mark_login(session_id)
                if shown and shown.takes_text:
                    if body.dialog_rule is not None and body.dialog_rule != shown.rule:
                        raise Conflict("that text dialog is no longer open")
                    if body.images or body.attachments:
                        raise Conflict("the dialog takes text only")
                    self._type_into_dialog(session_id, body)
                    self._clear_login_notice(session_id)
                    return False
                if body.dialog_rule is not None or (session.pending and session.pending.takes_text):
                    raise Conflict("that text dialog is no longer open")
                runtime = self._dialog_runtime(session)
                dismissed_question = False
                if runtime and self._is_dismissible_pane_question(session, shown):
                    assert shown is not None
                    dismissed_question = True
                    dismissed, prefer_pane, shown = self._dismiss_pane_question(session_id, session, runtime, shown)
                    if dismissed:
                        with self._held_lock:
                            queued = any(item.deliver_after for item in self._held.get(session_id, {}).values())
                        if not queued:
                            if prefer_pane:
                                self._send_input(session_id, body, prefer_pane=True)
                            else:
                                self.send_input(session_id, body)
                            self._clear_login_notice(session_id)
                            self.terminal.monitor.sessions_changed()
                            return False
                elif (source := self.source_of(session_id)) is not None and self._is_dismissible_source_question(
                    session
                ):
                    try:
                        source.deny(session_id)
                    except Conflict:
                        pass
                    else:
                        self.terminal.monitor.sessions_changed()
                if runtime and (
                    dismissed_question or runtime.holds_input(shown.rule if shown else session.matched_rule)
                ):
                    cached_prompt = self._at_prompt(session)
                    dialog = (shown_is_dialog(shown) and not (shown and shown.above_prompt)) or cached_prompt
                    automatic = (
                        not dialog
                        or bool(shown and shown.deliver_after)
                        or (dismissed_question and not (shown and shown.login))
                    )
                    if cached_prompt and not dismissed_question and session.matched_rule not in runtime.deliver_after:
                        automatic = False
                    with self._held_lock:
                        waiting = self._held.get(session_id, {})
                        held = dialog or any(item.deliver_after for item in waiting.values())
                        if held:
                            waiting[uuid4().hex] = HeldInput(body, automatic)
                            self._held[session_id] = waiting
                            if (shown and shown.login) or (session.pending and session.pending.login):
                                self._held_login.add(session_id)
                    if held:
                        self._keep_held(session_id)
                        self.terminal.monitor.sessions_changed()
                        return True
            elif self.held(session_id):
                self._observe_held_login(session_id)
            if prefer_pane:
                self._send_input(session_id, body, prefer_pane=True)
            else:
                self.send_input(session_id, body)
            if body.text is not None:
                self._clear_login_notice(session_id)
                if shown is not None and shown.above_prompt and shown.state == AgentState.NEEDS_ANSWER:
                    live = self.local.live_of(session_id)
                    live.dismissed_async_question_id = active_async_question_id(
                        ScreenState(shown, "", since=0.0), live.async_questions
                    )
                    live.effective = None
                    self.terminal.monitor.sessions_changed()
            return False

    def _send_or_hold_linked(self, session_id: str, body: SendInput) -> bool:
        """A linked pane's message (under its input lock): sent while its session is idle and nothing waits
        before it; else held, and sent by itself at its next idle (`_deliver_session_input`). If the linked
        session is waiting on an agent question, the question is dismissed first. OpenCode would take a
        message while it works too; holding it here keeps what it does then out of the question."""
        session = self.get(session_id)
        if session.archived_at:
            raise Conflict("this session is archived")
        if body.dialog_rule is not None:
            raise Conflict("that text dialog is no longer open")
        if self._is_dismissible_source_question(session) and (linker := self._linker(session_id)) is not None:
            try:
                linker.deny(session_id)
            except Conflict:
                pass
            else:
                self.terminal.monitor.sessions_changed()
                session = self.get(session_id)
        with self._held_lock:
            waiting = self._held.get(session_id, {})
            held = session.state != AgentState.IDLE or bool(waiting) or not self._takes_message(session_id)
            if held:
                waiting[uuid4().hex] = HeldInput(body, True)
                self._held[session_id] = waiting
        if held:
            self._keep_held(session_id)
            self.terminal.monitor.sessions_changed()
            return True
        self.send_input(session_id, body)
        return False

    def _deliver_linked(self, session_id: str, key: str) -> None:
        """One held message to a linked pane. Nothing sent (the link went down, no conversation yet): it goes back
        at the head of the queue. Its send tried and failed (it may have reached the server): not tried again by
        itself, but said as unsent, for the owner to send again or let go."""
        body = self._take_held(session_id, key)
        try:
            self.send_input(session_id, body)
        except (NotSent, NoConversation):
            with self._held_lock:
                waiting = self._held.get(session_id, {})
                self._held[session_id] = {key: HeldInput(body, True), **waiting}
            self._keep_held(session_id)
            self.terminal.monitor.sessions_changed()
        except Exception:  # noqa: BLE001 - its text is not logged
            logger.warning("a held message to %s could not be sent: said as unsent", session_id)
            with self._held_lock:
                self._linked_unsent[session_id] = (UnsentInput(id=uuid4().hex, at=datetime.now(UTC)), body)
            self._keep_held(session_id)
            self.terminal.monitor.sessions_changed()

    def forget_input(self, session_id: str) -> None:
        """Its session is gone (deleted, or archived: what was held then is counted into its archived view's notice,
        `SessionArchive.keep`)."""
        with self._held_lock:
            self._linked_unsent.pop(session_id, None)
            self._held.pop(session_id, None)
            self._held_login.discard(session_id)
            self._login_dropped.pop(session_id, None)
        self._keep_held(session_id)

    def input_ended(self, session_id: str) -> None:
        """Its agent stopped running here: ended for good (its record gone, or archived), what it held is let go
        (`forget_input`); interrupted (its machine restarted under it), its held messages stay, each now waiting for
        the owner: what was meant to go in by itself after a dialog would land in another run of its agent."""
        record = self.local.repo.get(session_id)
        if record is not None and record.interrupted_at is not None:
            self._require_owner(session_id)
        else:
            self.forget_input(session_id)

    def load_held(self, store: HeldInputStore) -> None:
        """What was held when the daemon last stopped, read back before anything sends: kept here from now on. That
        of a session no longer known here (its record gone, and no source's) is deleted: nothing would reach it."""
        found = store.load()
        for session_id in [sid for sid in found if self.local.repo.get(sid) is None and self.source_of(sid) is None]:
            del found[session_id]
            try:
                store.save(session_id, HeldState())
            except Exception:  # noqa: BLE001 - tried again at the next start
                logger.exception("session %s: its held input could not be deleted", session_id)
            else:
                logger.info("session %s: held input of a session no longer known deleted", session_id)
        with self._held_lock:
            for session_id, state in found.items():
                if state.items:
                    self._held[session_id] = dict(state.items)
                if state.login:
                    self._held_login.add(session_id)
                if state.login_notice:
                    self._login_dropped[session_id] = state.login_notice
                if state.unsent:
                    self._linked_unsent[session_id] = state.unsent
                self._kept_held[session_id] = held_mark(state)
            self.held_store = store
        if found:
            logger.info("held input read back for %d session(s)", len(found))

    def _keep_held(self, session_id: str) -> None:
        """Writes the session's held input as it is now (call it after each change, outside `_held_lock`). A write
        that fails is logged; what is held stays held here, only a restart would lose it."""
        if self.held_store is None:
            return
        with self._keeping_locks[hash(session_id) % len(self._keeping_locks)]:
            with self._held_lock:
                state = HeldState(
                    items=[(k, HeldInput(i.body, i.deliver_after)) for k, i in self._held.get(session_id, {}).items()],
                    login=session_id in self._held_login,
                    login_notice=self._login_dropped.get(session_id),
                    unsent=self._linked_unsent.get(session_id),
                )
            mark = held_mark(state)
            if self._kept_held.get(session_id, held_mark(HeldState())) == mark:
                return  # nothing changed since the last write (the login mark set again, say)
            try:
                self.held_store.save(session_id, state)
            except Exception:  # noqa: BLE001 - never its text
                self._kept_held.pop(session_id, None)  # unknown now: the next change writes it whole
                logger.exception("session %s: its held input could not be kept", session_id)
                return
            if state.empty:
                self._kept_held.pop(session_id, None)
            else:
                self._kept_held[session_id] = mark

    def _require_owner(self, session_id: str) -> None:
        with self._held_lock:
            changed = False
            for item in self._held.get(session_id, {}).values():
                if item.deliver_after:
                    item.deliver_after = False
                    changed = True
        if changed:
            self._keep_held(session_id)
            self.terminal.monitor.sessions_changed()

    def _clear_login_notice(self, session_id: str) -> None:
        with self._held_lock:
            cleared = self._login_dropped.pop(session_id, None)
        if cleared:
            self._keep_held(session_id)
            self.terminal.monitor.sessions_changed()

    def _mark_login(self, session_id: str) -> None:
        with self._held_lock:
            marked = session_id in self._held and session_id not in self._held_login
            if marked:
                self._held_login.add(session_id)
        if marked:
            self._keep_held(session_id)

    def _observe_held_login(self, session_id: str) -> None:
        self._input_screen(session_id)
        session = self.get(session_id)
        if session.pending and session.pending.login:
            self._mark_login(session_id)

    def _take_held(self, session_id: str, input_id: str) -> SendInput:
        with self._held_lock:
            waiting = self._held.get(session_id)
            if waiting is None or input_id not in waiting:
                raise NotFound("that held message is no longer waiting")
            body = waiting.pop(input_id).body
            if not waiting:
                del self._held[session_id]
                self._held_login.discard(session_id)
        self._keep_held(session_id)
        self.terminal.monitor.sessions_changed()
        return body

    def resolve_held(self, session_id: str, input_id: str, *, type_now: bool) -> None:
        with self._input_lock(session_id):
            if type_now:
                shown = self._input_screen(session_id, required=True)
                if not shown_is_dialog(shown):
                    raise Conflict("there is no dialog to type into")
                session = self.get(session_id)
                if session.pending and session.pending.login:
                    self._mark_login(session_id)
                with self._held_lock:
                    if session_id in self._held_login:
                        raise Conflict("a message held during a login cannot be sent")
            body = self._take_held(session_id, input_id)
            if type_now:
                self._type_into_dialog(session_id, body)
                self._clear_login_notice(session_id)

    def _type_into_dialog(self, session_id: str, body: SendInput) -> None:
        if body.steer is not None:
            body = body.model_copy(update={"steer": None})
        try:
            self.send_input(session_id, body)
        except Exception:  # noqa: BLE001 - an input error may contain the text
            raise Conflict("could not type into the dialog") from None

    def deliver_held(self) -> None:
        """Only release text explicitly held for a safe dialog. A login invalidates the whole queue."""
        with self._held_lock:
            waiting = list(self._held)
        for session_id in waiting:
            with self._input_lock(session_id):
                self._deliver_session_input(session_id)

    def _deliver_session_input(self, session_id: str) -> None:
        session = self.find(session_id)
        if session is None or session.archived_at:
            self.forget_input(session_id)
            return
        if session.pane_stopped:  # kept for the owner (`input_ended`), and for its archived view's notice
            self._require_owner(session_id)
            return
        if self._linker(session_id) is not None:
            if session.state == AgentState.IDLE and self._takes_message(session_id):  # one turn per message
                with self._held_lock:
                    first = next(iter(self._held.get(session_id, {})), None)
                if first is not None:
                    self._deliver_linked(session_id, first)
            return
        if session.pending and session.pending.login:
            self._mark_login(session_id)
        elif self._at_prompt(session):
            runtime = self._dialog_runtime(session)
            if runtime is None or session.matched_rule not in runtime.deliver_after:
                self._require_owner(session_id)
        while True:
            try:
                shown = self._input_screen(session_id, required=True)
            except Conflict:
                return
            if shown and shown.login:
                return
            with self._held_lock:
                login = session_id in self._held_login
                if login:
                    self._held.pop(session_id, None)
                    self._held_login.discard(session_id)
                    self._login_dropped[session_id] = uuid4().hex
                automatic = next(
                    (key for key, item in self._held.get(session_id, {}).items() if item.deliver_after), None
                )
            if login:
                self._keep_held(session_id)
                self.terminal.monitor.sessions_changed()
                return
            if automatic is None or shown_is_dialog(shown) or self._at_prompt(session):
                return
            body = self._take_held(session_id, automatic)
            try:
                self.send_input(session_id, body)
            except Exception:  # noqa: BLE001 - a paste may have landed; never retry it blindly
                logger.warning("a held message to %s could not be sent", session_id)
                with self._held_lock:  # back first, for the owner to send or drop: never lost unsaid
                    self._held[session_id] = {automatic: HeldInput(body, False), **self._held.get(session_id, {})}
                self._keep_held(session_id)
                self.terminal.monitor.sessions_changed()
                return
            self._clear_login_notice(session_id)

    def held(self, session_id: str) -> int:
        with self._held_lock:
            return len(self._held.get(session_id, {}))

    def _linker(self, session_id: str) -> Linker | None:
        """Its pane's link to its agent's own server, when it is up (`sessions/linking.py`)."""
        linker = self.local.linker
        return linker if linker is not None and linker.linked(session_id) else None

    def _takes_message(self, session_id: str) -> bool:
        linker = self.local.linker
        return linker is None or linker.takes_message(session_id)

    def _expecting(self, session_id: str, expected: str | None) -> None:
        """Conflict when the owner answered a request (`expected`, `PendingAction.request_id`) that is no longer
        the one waiting; one with no id to compare is answered as before."""
        if expected is None:
            return
        pending = self.get(session_id).pending
        if pending is not None and pending.request_id is not None and pending.request_id != expected:
            raise Conflict(ANSWERED_ELSEWHERE)

    def approve(
        self, session_id: str, option: str | None, answers: Answers | None = None, expected: str | None = None
    ) -> ApprovalResult:
        if answers is not None and (starts := self.local.fresh_starts) is not None and starts.phase(session_id):
            raise Conflict(UNDER_WAY)  # answers may hold words typed in; a choice is a key in its dialog, let through
        source = self.source_of(session_id)
        if source is None and (linker := self._linker(session_id)) and linker.answers_for(session_id):
            # Its server holds the request: answered there, as it lists it now (gone, or another: Conflict).
            picked = linker.approve(session_id, option, answers, expected)
            return ApprovalResult(session_id=session_id, state=AgentState.BUSY, option=picked)
        self._expecting(session_id, expected)
        if source is None:
            with self._input_lock(session_id):
                if self.held(session_id):
                    self._observe_held_login(session_id)
                return self.approvals.approve(session_id, option, answers=answers)
        state, picked = source.approve(session_id, option, answers, expected)
        return ApprovalResult(session_id=session_id, state=state, option=picked)

    def fresh_start(
        self,
        session_id: str,
        check_only: bool,
        message: str | None = None,
        *,
        prompt: str = "",
        sender: str | None = None,
    ) -> FreshStartMessage:
        """Blocking. Starts it fresh (`sessions/fresh_start.py`), or with `check_only` says what its handover would be;
        Conflict (why) when it cannot now. `message`: the handover with its role filled in (a hub's, to its node);
        None: this daemon's setting, with the role this daemon knows."""
        session = self.get(session_id)
        if session.archived_at:
            raise Conflict("this session is archived")
        if message is None:
            message = with_role(self.fresh_start_message(), session.team_role)
            if not self.has_playbook(session.project):
                message = without_playbook(message)
            if prompt:
                message += "\n" + prompt
        source = self.source_of(session_id)
        if source is not None:
            if not isinstance(source, FreshStarting):
                raise Conflict("this session cannot start fresh from muxtower")
            try:
                said = source.fresh_start(session_id, message, check_only)
            except Unavailable as exc:
                # The node may have typed the command before its reply was lost.
                if not check_only and not isinstance(exc, NotSent):
                    self.fresh_sender(session_id, sender)
                raise
        elif (starts := self.local.fresh_starts) is None:
            raise Conflict("this session cannot start fresh from muxtower")
        else:
            said = starts.preview(session_id, message) if check_only else starts.start(session_id, message)
        if not check_only:
            self.fresh_sender(session_id, sender)
        return FreshStartMessage(session_id=session_id, message=said)

    def interrupt(self, session_id: str) -> AgentState:
        """Stops what it is doing (`Capabilities.interrupt`): its source's own way (`Interruptible`: an API call,
        a node's daemon), else its runtime's `interrupt` steps typed into its pane. Its state when asked; only one
        working is sent anything (idempotent): idle, or waiting on the owner (a prompt Escape would deny), not."""
        session = self.get(session_id)
        if session.archived_at:
            raise Conflict("this session is archived")
        if not session.capabilities.interrupt:
            raise Conflict("this session cannot be interrupted from muxtower")
        source = self.source_of(session_id)
        if source is not None:
            if not isinstance(source, Interruptible):
                raise Conflict("this session cannot be interrupted from muxtower")
            return source.interrupt(session_id)
        if (linker := self._linker(session_id)) is not None:
            linker.interrupt(session_id)  # its server's abort, of the session (or subagent) at work, if any
            return session.state
        if session.state != AgentState.BUSY:  # idle, or waiting on the owner: Escape there would deny the prompt
            return session.state
        runtime = self.local.runtimes.get(session.runtime)
        steps = runtime.config.interrupt if runtime else []
        if not steps:
            raise Conflict("this session cannot be interrupted from muxtower")
        record = self.local.record(session_id)
        with self._input_lock(session_id):
            current = self.get(session_id)
            if current.state != AgentState.BUSY or current.pending is not None or current.needs_attention:
                return current.state
            send_steps(self.local.tmux, record.pane, steps)
        return session.state

    def shows_trust_prompt(self, session_id: str) -> bool:
        """A trust prompt (`needs_trust`: a folder, an MCP server, hooks to review) is up: as it was last read,
        or as its screen reads now. Only the owner answers one: never an agent (MCP approve, send_message)."""
        session = self.get(session_id)
        if session.state == AgentState.NEEDS_TRUST:
            return True
        runtime = self._dialog_runtime(session)
        if runtime is None:
            return False
        try:
            text = self.screen(session_id, 0).text
        except (NotFound, Conflict, Unavailable):  # unread: as it was last read
            return False
        return runtime.classify(text).state == AgentState.NEEDS_TRUST

    def deny(self, session_id: str, expected: str | None = None) -> ApprovalResult:
        asked = self.find(session_id)
        result = self._deny(session_id, expected)
        if asked is not None and self._quits_when_declined(asked):
            try:
                self.declined(asked)
            except Exception:  # denied all the same: only what it would tell later is lost
                logger.exception("after denying %s", session_id)
        return result

    def _quits_when_declined(self, asked: Session) -> bool:
        """Whether saying no to what it asked can end it (`notify/ended.py`): a trust prompt, or a dialog whose
        no is its own keys (`deny`: quitting). A tool's permission declined never ends it."""
        if asked.state == AgentState.NEEDS_TRUST:
            return True
        runtime = self.local.runtimes.get(asked.runtime)
        return bool(runtime and runtime.has_own_deny(asked.matched_rule))

    def _deny(self, session_id: str, expected: str | None) -> ApprovalResult:
        source = self.source_of(session_id)
        if source is None and (linker := self._linker(session_id)) and linker.answers_for(session_id):
            linker.deny(session_id, expected)
            return ApprovalResult(session_id=session_id, state=AgentState.BUSY, option=None)
        self._expecting(session_id, expected)
        if source is None:
            with self._input_lock(session_id):
                if self.held(session_id):
                    self._observe_held_login(session_id)
                return self.approvals.deny(session_id)
        return ApprovalResult(session_id=session_id, state=source.deny(session_id, expected), option=None)
