"""The conversation of a session whose agent's id muxtower never learnt, found in its agent's store.

An agent that keeps its conversations in a store (OpenCode's database: a format with `find`) tells muxtower which one
a pane runs over its link. A pane that never linked (started before the link existed, or ended before it did) has
no id kept, so its conversation is looked for in the store: the top-level conversations started in its folder
(as given, and resolved: the store keeps a symlinked folder as its target) between the session's start, less a
little slack, and its end. One that another session already claims is left out. Exactly one left: it is this
session's. None or several: nothing is taken (a guess could show someone the wrong conversation), logged once.

What is found is kept as if the link had said it: the archive record's locator and its relaunch's agent id (so it
reads and resumes), an interrupted session's `agent_id`, and `session_agent_ids` either way."""

import json
import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from muxtower.sessions.archive import SessionArchive
from muxtower.sessions.ports import ArchiveRecord, SessionRecord, SessionRepository
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS, TranscriptKind, agent_id_of

logger = logging.getLogger(__name__)

SLACK = timedelta(seconds=30)  # a store's clock and muxtower's: the agent starts its conversation after the pane
TOLD_KEPT = 1000  # sessions told about, remembered so each is logged once (a bound: then told again)


class StoredFinder:
    def __init__(
        self, repo: SessionRepository, archive: SessionArchive, transcript_key: Callable[[str], str | None],
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:  # fmt: skip
        self.repo = repo
        self.archive = archive
        self.transcript_key = transcript_key
        self.clock = clock
        self._told: set[str] = set()
        self._told_lock = threading.Lock()

    def kind(self, runtime: str) -> TranscriptKind | None:
        """The runtime's format, when it keeps its conversations in a store it can be searched in."""
        kind = TRANSCRIPT_FORMATS.get(self.transcript_key(runtime) or "")
        return kind if kind is not None and kind.find is not None and kind.locate is not None else None

    def find(self, session_id: str, runtime: str, cwd: str, started: datetime, until: datetime | None) -> str | None:
        """Blocking. The agent's id of the one conversation this session ran (started in `cwd` between `started`
        and `until`, else now), unclaimed by any other session; None when there is not exactly one."""
        kind = self.kind(runtime)
        if kind is None or kind.find is None:
            return None
        found = kind.find(cwd, started - SLACK, until or self.clock())
        claimed = self.claimed(session_id) if found else set()
        left = [a for a in found if a not in claimed]
        if len(left) == 1:
            logger.info("session %s: its conversation found in its agent's store by its folder and time", session_id)
            return left[0]
        self._tell(session_id, len(left))
        return None

    def claimed(self, session_id: str) -> set[str]:
        """Blocking. Every agent id another session (live, interrupted or archived) has as its own."""
        ids = {agent for agent, owner in self.repo.agent_ids().items() if owner != session_id}
        ids |= {r.agent_id for r in self.repo.list() if r.agent_id and r.id != session_id}
        for record in self.archive.records():
            if record.session_id != session_id:
                ids |= _archived_ids(record, self.transcript_key)
        return ids

    def interrupted(self, record: SessionRecord) -> str | None:
        """Blocking. An interrupted session's agent id, found (its record is the caller's to keep); noted."""
        if record.agent_id:
            return record.agent_id
        agent = self.find(record.id, record.runtime, record.cwd, record.created_at, record.interrupted_at)
        if agent:
            self.repo.note_agent_ids(record.id, [agent])
        return agent

    def backfill(self) -> None:
        """Blocking, once at start: the archived and interrupted sessions kept before this looked, found now."""
        found = 0
        for record in self.archive.records():
            try:
                found += self._archived(record)
            except Exception:  # one record's trouble never stops the others
                logger.exception("archived session %s: looking for its conversation", record.session_id)
        for session in self.repo.list():
            if not session.interrupted_at or session.agent_id:
                continue
            agent = self.interrupted(session)
            if agent and (fresh := self.repo.get(session.id)) and fresh.interrupted_at and not fresh.agent_id:
                fresh.agent_id = agent  # read again: kept as it is now (resumed meanwhile: left alone)
                self.repo.upsert(fresh)
                found += 1
        if found:
            logger.info("found the conversations of %d sessions in their agents' stores", found)

    def _archived(self, record: ArchiveRecord) -> int:
        if record.transcript is not None or record.relaunch is None:
            return 0  # read from where it is, or never run by muxtower here (a node's: read on its node)
        relaunch = _json(record.relaunch)
        view = _json(record.session)
        runtime, cwd, created = view.get("runtime"), view.get("cwd"), view.get("created_at")
        if relaunch.get("agent_id") or not isinstance(runtime, str) or not isinstance(cwd, str):
            return 0
        kind = self.kind(runtime)
        if kind is None or kind.locate is None or not isinstance(created, str):
            return 0
        agent = self.find(record.session_id, runtime, cwd, datetime.fromisoformat(created), record.archived_at)
        locator = kind.locate(agent) if agent else None
        if agent is None or locator is None:
            return 0
        if not self.archive.found(record, locator, json.dumps({**relaunch, "agent_id": agent})):
            return 0  # changed meanwhile (resumed, deleted): left as it is now
        self.repo.note_agent_ids(record.session_id, [agent])
        return 1

    def _tell(self, session_id: str, count: int) -> None:
        with self._told_lock:
            if session_id in self._told:
                return
            if len(self._told) >= TOLD_KEPT:
                self._told.clear()
            self._told.add(session_id)
        what = "none" if count == 0 else f"{count}, not told apart"
        logger.info("session %s: no conversation of its own found in its agent's store (%s)", session_id, what)


def _archived_ids(record: ArchiveRecord, transcript_key: Callable[[str], str | None]) -> set[str]:
    """The agent ids an archived session has: its locator's, its relaunch's."""
    ids: set[str] = set()
    if record.relaunch and isinstance(agent := _json(record.relaunch).get("agent_id"), str) and agent:
        ids.add(agent)
    runtime = _json(record.session).get("runtime") if record.transcript else None
    if record.transcript and isinstance(runtime, str):
        key = transcript_key(runtime)
        if key is not None and (agent := agent_id_of(record.transcript, key)):
            ids.add(agent)
    return ids


def _json(text: str) -> dict[str, Any]:
    try:
        found = json.loads(text)
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}
