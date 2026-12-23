"""Whether an archived session can be started again here, and if not why (`RecoveryService.resume`): it
ran here in tmux, its runtime resumes, its conversation's id was kept and its transcript is still here, its
folder too. The archived list asks this of every archived session each time it is listed: what was found
of a conversation is kept until the files say it may have changed."""

import json
import os
import threading
import time
from collections.abc import Callable
from typing import Any

from muxtower.agents.account_models import AccountBinding
from muxtower.agents.home import AgentHome
from muxtower.errors import Invalid
from muxtower.sessions.models import ResumeBlock, Session
from muxtower.sessions.ports import ArchiveRecord, ConversationLookup, SessionSource
from muxtower.sessions.service import SessionService
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS, TranscriptKind, agent_id_of, file_of

# How long whether an archived session's conversation is found holds while nothing says it changed: a
# transcript rewritten in place (a `continued-in` added) changes no folder.
FOUND_SECONDS = 30.0
RAN_HERE = (SessionSource.LAUNCHED, SessionSource.ADOPTED)  # in tmux: what muxtower can start again
NOT_OURS = "muxtower never ran it: it ran in Claude's app or on Remote Control only, so start it there"


def archived_accounts(
    records: list[ArchiveRecord], runtime: str, agent: str, transcript_key: str | None = None
) -> list[AccountBinding | None]:
    """`transcript_key`: the runtime's transcript format, which reads the agent's id off a transcript."""
    matches = []
    for record in records:
        kept = relaunch_of(record)
        if (kept.get("agent_id") or agent_id_of(record.transcript, transcript_key)) != agent:
            continue
        if Session.model_validate_json(record.session).runtime != runtime:
            continue
        matches.append(AccountBinding.model_validate(kept["account"]) if kept.get("account") else None)
    return matches


def relaunch_of(record: ArchiveRecord) -> dict[str, Any]:
    """What starts it again, as kept (`SessionArchive.keep`)."""
    try:
        kept = json.loads(record.relaunch or "{}")
    except ValueError:
        kept = {}
    return kept if isinstance(kept, dict) else {}


class _Look:
    """One look at archived sessions: what was read for it once, for all of them."""

    def __init__(self, live: bool) -> None:
        self.live = live
        self.generation: int | None = None  # of the files and remote ids (`Resumability._generation_of`)
        self.formers: dict[str, str] = {}  # the remote ids
        self._dirs: dict[str, bool] = {}

    def is_dir(self, path: str) -> bool:
        if path not in self._dirs:
            self._dirs[path] = os.path.isdir(path)
        return self._dirs[path]


class Resumability:
    def __init__(
        self, sessions: SessionService, processes: ConversationLookup | None, node_online: Callable[[str], bool]
    ) -> None:
        self.sessions = sessions
        self.processes = processes  # finds a conversation's transcript, and where it went on
        self.node_online = node_online
        # The files and remote ids as last read (`resumable_all`), and one more each time they changed.
        self._stamp: tuple[object, dict[str, str]] | None = None
        self._generation = 0
        # Per archived session: whether its conversation was found, while its record (the same object: a
        # change replaces it) and the files and remote ids (the generation) stay the same.
        self._found: dict[str, tuple[ArchiveRecord, int, float, ResumeBlock | None]] = {}
        # Per locator its agent's store was seen to keep: the store's file then (`TranscriptKind.stamp`), and when.
        self._kept: dict[str, tuple[object, float]] = {}
        self._found_lock = threading.Lock()

    def transcript(self, record: ArchiveRecord, agent: str) -> str | None:
        raw = relaunch_of(record).get("account")
        return self._lookup(agent, AccountBinding.model_validate(raw) if raw else None)

    def transcript_for(self, agent: str, account: AccountBinding | None = None) -> str | None:
        """Resolves a conversation's transcript path on disk for `agent` (and optional `account`)."""
        return self._lookup(agent, account)

    def _lookup(self, agent: str, account: AccountBinding | None) -> str | None:
        if account:
            readers = self.sessions.account_readers
            return readers.transcript(AgentHome(account.runtime, account.root), agent) if readers else None
        return self.processes.transcript_for(agent) if self.processes else None

    def main_agent(self, runtime: str, agent: str, account: AccountBinding | None) -> str:
        """Resolve a previously stored helper through the same account's conversation lookup."""
        key = self.sessions.transcript_key(runtime)
        kind = TRANSCRIPT_FORMATS.get(key or "")
        if not kind or not kind.parent:
            return agent
        return agent_id_of(self._lookup(agent, account), key) or agent

    def _looks_up_continuations(self, view: Session) -> bool:
        runtime = self.sessions.runtimes.get(view.runtime)
        return bool(runtime and runtime.config.lookup_continued_transcript)

    def agent_of(self, record: ArchiveRecord, view: Session, formers: dict[str, str] | None = None) -> str | None:
        """The agent's own id of an archived session's conversation: as kept, else its transcript's name,
        else from what a Remote Control session of it left; then where it went on (`continued-in`)."""
        key = self.sessions.transcript_key(view.runtime)
        agent = relaunch_of(record).get("agent_id") or agent_id_of(record.transcript, key)
        if agent is None and self.processes is not None and view.account_id is None:
            formers = self.sessions.repo.remote_ids() if formers is None else formers
            remote_ids = [r for r, s in formers.items() if s == view.id]
            for remote_id in filter(None, [record.remote_id, *remote_ids]):
                if agent := self.processes.agent_for_remote(remote_id):
                    break
        if agent and self._looks_up_continuations(view) and self.processes is not None:
            latest = self.transcript(record, agent)
            agent = agent_id_of(latest, key) or agent if latest else agent
        return agent

    def _stored_kind(self, view: Session) -> TranscriptKind | None:
        """Its format, when its conversations are kept in its agent's own store (not a file of its own)."""
        kind = TRANSCRIPT_FORMATS.get(self.sessions.transcript_key(view.runtime) or "")
        return kind if kind is not None and kind.store is not None else None

    def _exists(self, kind: TranscriptKind, locator: str, live: bool) -> bool:
        """Whether its agent's store still keeps a conversation: asked again (the store opened) once its file changed,
        after `FOUND_SECONDS` at the latest, and always when `live`. A no is never kept: a store that could not be
        read for a moment says no too."""
        assert kind.exists is not None
        stamp = kind.stamp(locator) if kind.stamp is not None else None  # before the store is asked
        now = time.monotonic()
        with self._found_lock:
            known = self._kept.get(locator)
        if not live and stamp is not None and known and known[0] == stamp and now - known[1] < FOUND_SECONDS:
            return True
        exists = kind.exists(locator)
        with self._found_lock:
            if exists and stamp is not None:
                self._kept[locator] = (stamp, now)
            else:
                self._kept.pop(locator, None)
        return exists

    def _transcript_gone(self, record: ArchiveRecord, view: Session, agent: str, live: bool) -> bool:
        if (kind := self._stored_kind(view)) is not None:
            # One store for all its conversations: the file outlives one deleted there. Kept only with a locator.
            if not record.transcript:
                return True
            if kind.exists is not None:
                return not self._exists(kind, record.transcript, live)
            return not os.path.exists(file_of(record.transcript, kind.key))
        if view.account_id is not None or (self._looks_up_continuations(view) and self.processes is not None):
            return self.transcript(record, agent) is None
        key = self.sessions.transcript_key(view.runtime)
        return bool(record.transcript) and not os.path.exists(file_of(record.transcript or "", key))

    def resumable(self, record: ArchiveRecord, view: Session) -> ResumeBlock | None:
        """None when it can be started again; else why not (`ResumeBlock`). A node's is told by its node; here
        only whether that node is online. Looked at now, nothing kept believed: asked just before it is started."""
        return self.resumable_all([(record, view)], live=True)[0]

    def _generation_of(self, files: object, formers: dict[str, str]) -> int:
        """The number of the files and remote ids as they are now: compared once here, not once per session."""
        with self._found_lock:
            if self._stamp != (files, formers):
                self._stamp = (files, formers)
                self._generation += 1
            return self._generation

    def resumable_all(
        self, archived: list[tuple[ArchiveRecord, Session]], live: bool = False
    ) -> list[ResumeBlock | None]:
        """`resumable` for each, the files looked at once for all of them: what was found of a conversation
        is kept until a transcript or process file comes or goes, a session's remote ids change, or
        `FOUND_SECONDS` pass; `live`: nothing kept is believed."""
        look = _Look(live)

        def current() -> int:
            if look.generation is None:
                look.formers.update(self.sessions.repo.remote_ids())
                files = self.processes.stamp() if self.processes is not None else None
                look.generation = self._generation_of(files, dict(look.formers))
            return look.generation

        blocks = [self._resumable(record, view, current, look) for record, view in archived]
        if len(archived) > 1:  # a whole list: those no longer archived are let go
            ids = {record.session_id for record, _ in archived}
            locators = {record.transcript for record, _ in archived}
            with self._found_lock:
                self._found = {k: v for k, v in self._found.items() if k in ids}
                self._kept = {k: v for k, v in self._kept.items() if k in locators}
        return blocks

    def _resumable(
        self, record: ArchiveRecord, view: Session, current: Callable[[], int], look: "_Look"
    ) -> ResumeBlock | None:
        if view.node:
            if not self.node_online(view.node):
                return ResumeBlock(code="offline", reason=f"{view.node} is offline: it can be started again there")
            return None
        if view.source not in RAN_HERE:
            return ResumeBlock(code="not_ours", reason=NOT_OURS)
        try:
            runtime = self.sessions.resolve_runtime(view.runtime)
        except Invalid:
            runtime = None
        if runtime is None or not runtime.config.resume:
            return ResumeBlock(code="runtime", reason=f"{view.runtime} conversations cannot be resumed")
        blocked = self._found_block(record, view, current, look)
        if blocked:
            return blocked
        if not look.is_dir(view.cwd or ""):
            return ResumeBlock(code="folder", reason=f"its folder {view.cwd} is gone: pick another")
        return None

    def _found_block(
        self, record: ArchiveRecord, view: Session, current: Callable[[], int], look: "_Look"
    ) -> ResumeBlock | None:
        """Why its conversation cannot be found here, if it cannot: kept per `resumable_all`. Only Claude
        Code's lookups are kept (the others' are one file's existence: asked each time)."""
        if not self._looks_up_continuations(view):
            return self._find(record, view, current, look)
        generation, now = current(), time.monotonic()
        with self._found_lock:
            known = self._found.get(record.session_id)
        if not look.live and known and known[0] is record and known[1] == generation and now - known[2] < FOUND_SECONDS:
            return known[3]
        blocked = self._find(record, view, current, look)
        with self._found_lock:
            self._found[record.session_id] = (record, generation, now, blocked)
        return blocked

    def _find(
        self, record: ArchiveRecord, view: Session, current: Callable[[], int], look: "_Look"
    ) -> ResumeBlock | None:
        current()  # the files read now, before they are looked in (`ClaudeProcesses.stamp`)
        agent = self.agent_of(record, view, look.formers)
        if agent is None:
            return ResumeBlock(code="transcript", reason="its conversation's id was not kept, so it cannot be found")
        if self._transcript_gone(record, view, agent, look.live):
            if self._stored_kind(view) is not None:
                label = view.runtime_label or view.runtime
                return ResumeBlock(code="transcript", reason=f"its conversation is gone from {label}'s history")
            return ResumeBlock(code="transcript", reason="its conversation's transcript is gone from this machine")
        return None
