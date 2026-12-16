"""Every session, whatever its source: local tmux sessions plus the optional other sources.

The one place that knows which source a session lives in. Routes and the stream ask it; it checks the
session's capabilities and hands the action to the local services or to the owning source, so a client
gets a 409 instead of keys sent to the wrong place.
"""

import builtins
import logging
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from muxtower.approval.models import Answers, ApprovalResult
from muxtower.approval.service import ApprovalService
from muxtower.attachments.ports import Upload
from muxtower.attachments.store import as_pasted
from muxtower.errors import Conflict, NotFound
from muxtower.runtimes.models import DIALOG, AgentState
from muxtower.runtimes.spec import ANSI, Classification, Runtime
from muxtower.sessions.anchors import ProjectAnchors
from muxtower.sessions.archive import SessionArchive
from muxtower.sessions.decorate import decorate
from muxtower.sessions.file_reading import FileReading
from muxtower.sessions.folder_paths import FolderPaths, FolderSpelling
from muxtower.sessions.images import ImageFile, read_shown
from muxtower.sessions.marks import SessionMarks
from muxtower.sessions.media_reading import MediaReading
from muxtower.sessions.merged import merged
from muxtower.sessions.models import (
    AlsoWriting,
    Conversation,
    HeldInputDelivery,
    HeldInputView,
    Session,
    TriggerAsk,
    UpdateSession,
)
from muxtower.sessions.names import CODEX, REMOTE_CONTROL, NameSeen, SessionNames
from muxtower.sessions.naming import AgentName, as_seen, chosen
from muxtower.sessions.owner_marks import OwnerMarks
from muxtower.sessions.ports import (
    ClaudeProcessPort,
    InlineMediaSource,
    PaneInputSource,
    SessionSource,
    SessionSourcePort,
    TurnEndSource,
)
from muxtower.sessions.queued import NO_QUEUE, send_queued
from muxtower.sessions.service import SessionService
from muxtower.sessions.transcripts import Transcripts
from muxtower.sessions.turn_end import after_turn_end
from muxtower.shared.directory import Sharing
from muxtower.summaries.service import SummaryService
from muxtower.teams.ports import Checkout, TeamRecord
from muxtower.terminal.models import Resize, Screen, SendInput
from muxtower.terminal.service import TerminalService
from muxtower.terminal.submit import GONE

Capability = Literal["screen", "conversation", "resize", "terminate", "rename", "archive", "place"]
WHAT = {
    "screen": "a terminal screen", "conversation": "a structured conversation", "resize": "resizing",
    "terminate": "stopping", "rename": "renaming", "archive": "archiving", "place": "placing",
}  # fmt: skip

IMAGE_ITEMS = 2000  # how far back in a conversation its images can be read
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
    SessionSource.CODEX: CODEX,
    SessionSource.CODEX_SHARED: CODEX,
}


logger = logging.getLogger("muxtower.sessions")


PROMPT_STATES = frozenset(
    {AgentState.NEEDS_PERMISSION, AgentState.NEEDS_ANSWER, AgentState.NEEDS_TRUST, AgentState.PLAN_REVIEW}
)


def shown_is_dialog(shown: Classification | None) -> bool:
    return shown is not None and shown.state in PROMPT_STATES


@dataclass
class HeldInput:
    body: SendInput
    deliver_after: bool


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
        self._media_init()
        self._file_init()
        self.anchors = ProjectAnchors()
        self.folder_paths = FolderPaths()
        self._folder_spelling: FolderSpelling | None = None
        self._bridges_noted: set[tuple[str, str]] = set()  # (session, bridge) already kept (`note_remote_ids`)
        self.name_store: SessionNames | None = None  # every name a session went by (`names.py`), set by the app
        self.accounts = accounts  # the account a session here runs as (`agents/accounts.py`)
        self.concierge_id: str | None = None  # set by the concierge service once its session runs
        self.team: Callable[[str], TeamRecord | None] | None = None  # set by the team service: a session's role
        self.checkout: Callable[[str], Checkout] | None = None  # set by the team service: git, per folder here
        self.writing: Callable[[str], list[AlsoWriting]] | None = None  # set by the app: `writes/`
        self.trigger_asks: Callable[[str], list[TriggerAsk]] | None = None  # set by the app: `triggers/`
        # set by the app: whether a Remote Control session can be continued in a terminal, and why not now
        self.continuing: Callable[[Session], tuple[bool, str | None]] | None = None
        # set by the app: whether out-of-band side chat is available for a session (`side_chat/`)
        self.side_chat_available: Callable[[Session], bool] | None = None
        # set by the app: clears persisted side chat history when an archived session is deleted
        self.side_chat_clear: Callable[[str], None] | None = None
        self._held: dict[str, dict[str, HeldInput]] = {}
        self._held_login: set[str] = set()
        self._login_dropped: dict[str, str] = {}
        self._input_locks = [threading.Lock() for _ in range(32)]  # serialize sends and edits for a pane
        self._held_lock = threading.Lock()
        self._clock: Callable[[], float] = time.monotonic
        self._sleep: Callable[[float], None] = time.sleep
        self._dismiss_poll: float = DISMISS_POLL_SECONDS
        self._dismiss_wait: float = DISMISS_WAIT_SECONDS
        self.listed: Callable[[list[Session]], object] | None = None  # set by the app: told each new list
        self.steer_default: Callable[[], bool] = lambda: False  # set by the app: `[sessions] steer`
        self._listed: tuple[float, list[Session]] = (float("-inf"), [])  # the latest `list()`, and when it began
        self._listing = threading.RLock()  # one `list()` at a time: those that wait for it take its result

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
        with self._held_lock:
            waiting = self._held.get(session.id, {})
            held = [
                HeldInputView(
                    id=key, delivery=HeldInputDelivery.AUTO if item.deliver_after else HeldInputDelivery.OWNER
                )
                for key, item in waiting.items()
            ]
            notice = self._login_dropped.get(session.id)
        unsent = self.terminal.submits.unsent(session.id)
        return (
            session.model_copy(update={"held_inputs": held, "login_input_notice_id": notice, "unsent": unsent})
            if held or notice or unsent
            else session
        )

    def _linked(self, local: Session) -> Session:
        """A tmux session whose Claude Code also runs Remote Control is listed once (`merged`)."""
        source = self.source_of(local.remote_id) if local.remote_id else None
        if source is None or local.remote_id is None:
            return local
        try:
            record = self.local.repo.get(local.id)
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
        return [self._linked(s) for s in self.local.list()]

    def recent(self, max_age: float) -> list[Session]:
        """The latest `list()` when it is younger than `max_age` seconds (the stream lists at every change),
        else a new one: for those that look on their own schedule and can take one a little old."""
        at, found = self._listed
        return found[:] if time.monotonic() - at < max_age else self.list()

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
        if self.archive_store:
            self.archive_store.revive(v for _, v in listed)
        ended = self.archive_store.ended() if self.archive_store else set()
        locals_ = [s for s in self._locals() if s.id not in ended]
        remotes = [(source, v) for source, v in listed if v.id not in ended]
        # Remote Control sessions a live session's agent ran before (`note_remote_ids`) are folded into it,
        # here or on a node.
        owners = {s.id for s in locals_} | {v.id for _, v in remotes if v.node is not None}
        formers = {r: sid for r, sid in self.local.repo.remote_ids().items() if sid in owners}
        merged_into = {s.remote_id for s in locals_ if s.remote_id} | {v.remote_id for _, v in remotes if v.remote_id}
        merged_into |= set(formers)
        kept = [v for source, v in remotes if v.id not in merged_into and self.source_of(v.id) is source]
        if self.name_store:
            for v in kept:
                if v.node is None and v.source in SOURCE_NAMES:
                    self.name_store.note(v.id, v.name, SOURCE_NAMES[v.source])
        archived = self.archive_store.views() if self.archive_store else []
        listed_as = formers | {s.remote_id: s.id for s in locals_ if s.remote_id}
        decorated = [self._decorate(_as_listed(s, listed_as)) for s in locals_ + kept]
        archived = [self._with_side_chat(_as_listed(self._continuable(s), listed_as)) for s in archived]
        spelling = self.folder_paths.choose(s.cwd for s in decorated + archived if self.owns_folder(s))
        self._folder_spelling = spelling
        live = self.anchors.apply(self._folder_paths(s, spelling) for s in decorated)
        self._note_bridges(live)
        return live + [self._folder_paths(s, spelling) for s in archived]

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
        so that once it has ended, its bridge goes with it (`ended_bridges.py`) instead of staying on its own."""
        new = [(s.id, s.remote_id) for s in live if s.remote_id and (s.id, s.remote_id) not in self._bridges_noted]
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

    def _with_side_chat(self, s: Session) -> Session:
        if self.side_chat_available and not s.capabilities.side_chat and self.side_chat_available(s):
            return s.model_copy(update={"capabilities": s.capabilities.model_copy(update={"side_chat": True})})
        return s

    def _get(self, session_id: str) -> Session:
        if self.archive_store and (archived := self.archive_store.get(session_id)):
            return self._with_side_chat(self._continuable(archived))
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
            raise Conflict(f"{WHAT[capability]} is not available for this session")
        return session

    def names(self, session_id: str) -> Sequence[NameSeen]:
        """Blocking. Its other names, latest first (`names.py`); its past ones read from its transcript once."""
        session = self.get(session_id)
        if self.name_store is None:
            return []
        self.name_store.backfill(session.id, self.local.transcript_of(session.id))
        return self.name_store.offered(session.id, session.name)

    def conversation(self, session_id: str, after: int, limit: int, around: int | None = None) -> Conversation:
        """From the transcript of the Claude Code in the session's pane (the whole history, also for one that
        runs Remote Control), else from the session's source. `around`: the items from that seq on, read
        where they are (a search led there): a transcript's, else as `after`."""
        session = self.require(session_id, "conversation")
        if session.archived_at and self.archive_store:
            record = self.archive_store.record(session_id)
            if around is not None and record and record.transcript and self.transcripts:
                return self.transcripts.window(session_id, record.transcript, around, limit)
            return self.archive_store.conversation(session_id, around - 1 if around else after, limit)
        path = self.local.transcript_of(session_id) if self.source_of(session_id) is None else None
        if path and self.transcripts:
            if around is not None:
                return self.transcripts.window(session_id, path, around, limit)
            return self.transcripts.conversation(session_id, path, after, limit)
        if around is not None:
            after = around - 1
        remote_id = session.remote_id or session_id
        if source := self.source_of(remote_id):
            return source.conversation(remote_id, after, limit).model_copy(update={"session_id": session_id})
        raise Conflict("this session has no conversation to read")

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
        path = self._transcript_of(self.get(session_id))
        return bool(path and self.transcripts and self.transcripts.shows(path, written))

    def _linked_earlier(self, session_id: str, target: str) -> bool:
        path = self._transcript_of(self.get(session_id))
        return bool(path and self.transcripts and self.transcripts.links(path, target))

    def _inline_data(self, session_id: str, seq: int, index: int) -> str:
        """The base64 of an image inside a tool's result, read again where the conversation is: its transcript (a
        pane's, or an archived session's), else its source's log (Remote Control)."""
        session = self.require(session_id, "conversation")
        path = self._transcript_of(session)
        if path and self.transcripts:
            return self.transcripts.inline(path, seq, index)
        remote_id = session.remote_id or session_id
        source = self.source_of(remote_id)
        if isinstance(source, InlineMediaSource):
            return source.inline(remote_id, seq, index)
        raise NotFound("the conversation shows no such image")

    def transcript_paths(self) -> dict[str, str]:
        """Local sessions and the transcript their conversation is read from."""
        return {s.id: path for s in self.local.list() if (path := self.local.transcript_of(s.id))}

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
            self.forget_input(session_id)
            if self.side_chat_clear:
                self.side_chat_clear(session_id)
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

    def send_input(self, session_id: str, body: SendInput) -> None:
        self._send_input(session_id, body)

    def _send_input(self, session_id: str, body: SendInput, *, prefer_pane: bool = False) -> None:
        session = self.get(session_id)
        if session.archived_at:
            raise Conflict("this session is archived")
        keys = session.capabilities.keys
        if body.key is not None and keys and body.key not in keys:
            raise Conflict(f"this session takes only these keys: {', '.join(keys)}")
        source = self.source_of(session_id)
        if body.images and not session.capabilities.images:
            raise Conflict("this session takes no images")
        if body.attachments and source is not None:
            raise Conflict(PICTURES_ONLY)
        remote = self.source_of(session.remote_id) if session.remote_id else None
        if (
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
            self.terminal.send(session_id, body)
        elif body.text is not None:
            source.send_text(session_id, body.text, body.images)  # a message is sent whole; `enter` is implied
        elif body.key is not None:
            source.send_key(session_id, body.key)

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
        return bool(runtime and runtime.config.hold_dialog_input and session.state in PROMPT_STATES)

    def send_if_no_dialog(self, session_id: str, body: SendInput) -> bool:
        """Send a teammate's message only after checking the pane under the same lock as owner input."""
        with self._input_lock(session_id):
            if self.get(session_id).needs_attention or shown_is_dialog(self._input_screen(session_id, required=True)):
                return False
            self.send_input(session_id, body)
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
        if shown and shown.state in PROMPT_STATES:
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
        screen_state = runtime.classify(ANSI.sub("", ansi)).state
        if screen_state in PROMPT_STATES:
            raise Conflict("it is showing a dialog")
        if screen_state == AgentState.BUSY:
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
        """A non-pane source waiting on an agent question, never a login/text/dialog prompt."""
        pending = session.pending
        return bool(
            session.state == AgentState.NEEDS_ANSWER
            and pending is not None
            and not pending.login
            and not pending.takes_text
            and pending.kind != DIALOG
        )

    @staticmethod
    def _is_dismissible_pane_question(session: Session, shown: Classification | None) -> bool:
        """A pane showing an agent question the owner may skip by sending a message instead."""
        if shown is None or not shown_is_dialog(shown) or shown.login or shown.takes_text:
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
        steps = runtime.config.deny.send
        if not steps:
            return False, False, shown
        record = self.local.record(session_id)
        for step in steps:
            if step.text is not None:
                self.local.tmux.send_text(record.pane, step.text)
            elif step.key is not None:
                self.local.tmux.send_key(record.pane, step.key)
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
                if runtime and (dismissed_question or runtime.config.hold_dialog_input):
                    cached_prompt = self._at_prompt(session)
                    dialog = shown_is_dialog(shown) or cached_prompt
                    automatic = (
                        not dialog
                        or bool(shown and shown.deliver_after)
                        or (dismissed_question and not (shown and shown.login))
                    )
                    if cached_prompt and not dismissed_question and session.matched_rule not in runtime.deliver_after:
                        automatic = False
                    with self._held_lock:
                        waiting = self._held.get(session_id, {})
                        if dialog or any(item.deliver_after for item in waiting.values()):
                            waiting[uuid4().hex] = HeldInput(body, automatic)
                            self._held[session_id] = waiting
                            if (shown and shown.login) or (session.pending and session.pending.login):
                                self._held_login.add(session_id)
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
            return False

    def forget_input(self, session_id: str) -> None:
        with self._held_lock:
            self._held.pop(session_id, None)
            self._held_login.discard(session_id)
            self._login_dropped.pop(session_id, None)

    def _require_owner(self, session_id: str) -> None:
        with self._held_lock:
            changed = False
            for item in self._held.get(session_id, {}).values():
                if item.deliver_after:
                    item.deliver_after = False
                    changed = True
        if changed:
            self.terminal.monitor.sessions_changed()

    def _clear_login_notice(self, session_id: str) -> None:
        with self._held_lock:
            cleared = self._login_dropped.pop(session_id, None)
        if cleared:
            self.terminal.monitor.sessions_changed()

    def _mark_login(self, session_id: str) -> None:
        with self._held_lock:
            if session_id in self._held:
                self._held_login.add(session_id)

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
        if session is None or session.archived_at or session.interrupted_at:
            self.forget_input(session_id)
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
                self.terminal.monitor.sessions_changed()
                return
            if automatic is None or shown_is_dialog(shown) or self._at_prompt(session):
                return
            try:
                self.send_input(session_id, self._take_held(session_id, automatic))
            except Exception:  # noqa: BLE001 - a paste may have landed; never retry it blindly
                logger.warning("a held message to %s could not be sent", session_id)
                return
            self._clear_login_notice(session_id)

    def held(self, session_id: str) -> int:
        with self._held_lock:
            return len(self._held.get(session_id, {}))

    def approve(self, session_id: str, option: str | None, answers: Answers | None = None) -> ApprovalResult:
        source = self.source_of(session_id)
        if source is None:
            with self._input_lock(session_id):
                if self.held(session_id):
                    self._observe_held_login(session_id)
                return self.approvals.approve(session_id, option, answers=answers)
        state, picked = source.approve(session_id, option, answers)
        return ApprovalResult(session_id=session_id, state=state, option=picked)

    def deny(self, session_id: str) -> ApprovalResult:
        source = self.source_of(session_id)
        if source is None:
            with self._input_lock(session_id):
                if self.held(session_id):
                    self._observe_held_login(session_id)
                return self.approvals.deny(session_id)
        return ApprovalResult(session_id=session_id, state=source.deny(session_id), option=None)
