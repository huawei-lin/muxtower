"""Claude Code Remote Control sessions as muxtower sessions.

Every poll lists the account's active sessions. A session whose fingerprint (last event, worker and
bucket status, unread, title) changed gets its new events and details fetched; its conversation is
built from the structured event log, so nothing is read off a screen. State comes from the worker's
own status and the unanswered permission prompt in the log. Answering a prompt re-reads the log first.

The poll runs in a worker thread and requests in FastAPI's thread pool, so the cache is guarded by a
lock that is never held across a network call.
"""

import asyncio
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from muxtower.claude_conversation import SLOTS, ConversationBuilder
from muxtower.errors import LoginExpired, NotFound, Unavailable
from muxtower.infra.bus import EventBus
from muxtower.runtimes.errors import Errors
from muxtower.sessions.endable import CLOUD
from muxtower.sessions.models import Conversation, ConversationItem, ConversationNews, Session
from muxtower.sessions.turn_end import TurnEnd
from muxtower.sources.remote_control import lineage
from muxtower.sources.remote_control.actions import EVENTS_PER_PAGE, RcActions
from muxtower.sources.remote_control.lineage import Lineage
from muxtower.sources.remote_control.ports import LineageStore, PlaceStore, RawEvent, RemoteControlPort
from muxtower.sources.remote_control.view import RUNTIME, RcSession, to_session
from muxtower.subscriptions.parse import rate_limit_event

logger = logging.getLogger("muxtower.remote_control")

FIRST_LOAD_EVENTS = 150
MAX_EVENT_PAGES = 5
MAX_SESSION_PAGES = 4
FINGERPRINT = ("last_event_at", "worker_status", "status_bucket", "unread", "title")


@dataclass
class RcTick:
    changed: bool = False
    attention: list[str] = field(default_factory=list)
    conversation: dict[str, list[ConversationItem]] = field(default_factory=dict)


class RemoteControlSource(RcActions):
    runtime = RUNTIME  # its sessions are Claude Code's: their account, label and resume follow that runtime

    def __init__(self, port: RemoteControlPort, environments: dict[str, str]) -> None:
        self.port = port
        self.environments = environments
        self.errors: Errors | None = None  # how its runtime reads a failed turn's error
        self.sessions: dict[str, RcSession] = {}
        self._lock = threading.Lock()
        self._unsent: dict[str, list[ConversationItem]] = {}  # items read outside a poll, for the next tick
        self.login_expired = False  # the last poll was refused for the login: nothing here updates
        # Archived sessions of this source that name no parent, checked once for a fork's tag (archived
        # before forks were told apart): `archived.unplaced` / `archived.place`.
        self.archived: Any = None
        self._backfilled = False
        self._searching: threading.Thread | None = None  # where copies came from, looked for beside the polls
        self._found = False  # it placed one since the last poll
        self.lineages: LineageStore | None = None  # where sessions came from, kept: never worked out twice
        self.places: PlaceStore | None = None  # where each last ran (`_placed`), kept
        self._places: dict[str, tuple[str, str]] | None = None
        self._kept: dict[str, Lineage] | None = None  # what it held at start
        # A session refused for the plan's limit, or let through again (its `rate_limit_event`): this machine's
        # Claude plan (`subscriptions/`), whose sign-in Remote Control reads with. Called under the lock.
        self.on_limit: Callable[[bool, datetime | None], None] | None = None

    # --- reading ------------------------------------------------------------------------------

    def owns(self, session_id: str) -> bool:
        with self._lock:
            return session_id in self.sessions

    def views(self) -> list[Session]:
        with self._lock:
            forks = lineage.forks(self.sessions)
            return [lineage.placed(s, forks) for s in self.sessions.values() if s.view is not None]

    def firsts(self) -> dict[str, str]:
        """Each listed session's first message id (`Lineage.first`), which names its conversation, but for
        forks and side chats (whose first message is another conversation's)."""
        with self._lock:
            return {
                sid: rc.lineage.first
                for sid, rc in self.sessions.items()
                if rc.lineage.first and not rc.lineage.parent and not rc.lineage.side_chat
            }

    def _session(self, session_id: str) -> RcSession:
        found = self.sessions.get(session_id)
        if found is None or found.view is None:
            raise NotFound(f"unknown session {session_id}")
        return found

    def get(self, session_id: str) -> Session:
        with self._lock:
            return lineage.placed(self._session(session_id), lineage.forks(self.sessions))

    def turn_end(self, session_id: str) -> TurnEnd | None:
        with self._lock:
            found = self.sessions.get(session_id)
            return found.builder.turn_end if found is not None else None

    def conversation(self, session_id: str, after: int, limit: int) -> Conversation:
        with self._lock:
            builder = self._session(session_id).builder
            items = builder.after(after, limit)
            latest = max(builder.items, default=0)
        return Conversation(session_id=session_id, items=items, latest_seq=latest)

    def inline(self, session_id: str, seq: int, index: int) -> str:
        """Network: the base64 of the `index`th image in the result of the tool call `seq` (`sessions/inline.py`),
        read again from the session's log, from that call's event on."""
        builder = ConversationBuilder()
        builder.inline_for = seq
        after = seq // SLOTS - 1
        for _ in range(MAX_EVENT_PAGES):
            page = self.port.events_after(session_id, after, EVENTS_PER_PAGE)
            builder.feed(page)
            if builder.inline_found is not None or len(page) < EVENTS_PER_PAGE:
                break
            after = max(e.seq for e in page)
        found = builder.inline_found or []
        if not 0 <= index < len(found):
            raise NotFound("the conversation shows no such image")
        return found[index][1]

    # --- fetching (network; no lock held) -----------------------------------------------------

    def _active(self) -> list[dict[str, Any]]:
        """Active sessions, newest first; stops paging at the first page with none."""
        found: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(MAX_SESSION_PAGES):
            page, cursor = self.port.list_sessions(cursor)
            active = [s for s in page if s.get("status") == "active" and s.get("id")]
            found += active
            if not active or not cursor:
                break
        return found

    def read_unlisted(self, session_id: str) -> tuple[Session, list[ConversationItem]]:
        """Blocking (HTTP). A session Remote Control no longer lists (archived there) read once, not cached: its
        view and conversation, for keeping it (`Continuer.restore`). NotFound: Remote Control has none."""
        detail = self.port.get_session(session_id)
        if not detail:
            raise NotFound(f"Remote Control has no session {session_id}")
        events = self._events_after(session_id, 0)
        rc = RcSession(raw={**detail, "id": session_id})
        with self._lock:
            rc.builder.feed(events)
            rc.folder.feed(events)
            rc.detail = detail
            view = self._placed(to_session(rc, self.environments, self.errors))
        return view, [rc.builder.items[seq] for seq in sorted(rc.builder.items)]

    def _events_after(self, session_id: str, seq: int) -> list[RawEvent]:
        events: list[RawEvent] = []
        for _ in range(MAX_EVENT_PAGES):
            page = self.port.events_after(session_id, seq, EVENTS_PER_PAGE)
            events += page
            if len(page) < EVENTS_PER_PAGE:
                break
            seq = max(e.seq for e in page)
        return events

    def _apply(self, rc: RcSession, events: list[RawEvent], detail: dict[str, Any]) -> list[ConversationItem]:
        """Under the lock: new events and details into the cache; returns the new or changed items."""
        items = rc.builder.feed(events)
        rc.folder.feed(events)
        if self.on_limit is not None:
            for event in events:
                if (limit := rate_limit_event(event.payload)) is not None:
                    self.on_limit(*limit)
        rc.detail = detail
        for key in ("status", "worker_status"):  # the details are newer than the listing
            if key in detail:
                rc.raw[key] = detail[key]
        rc.view = self._placed(to_session(rc, self.environments, self.errors))
        return items

    def _placed(self, view: Session) -> Session:
        """Under the lock. A session with an environment: where it runs, remembered. One without (a CLI
        session whose process has ended): shown where it last ran, offline, rather than nowhere."""
        if self.places is None:
            return view
        if self._places is None:
            self._places = self.places.load()
        known = self._places.get(view.id)
        if view.machine is not None:
            if view.machine != CLOUD and not view.machine.startswith("env "):
                now = (view.machine, view.cwd or (known[1] if known else ""))
                if known != now:
                    self._places[view.id] = now
                    self.places.save(view.id, *now)
            return view
        if known is None:
            return view
        return view.model_copy(update={"machine": known[0], "cwd": view.cwd or known[1], "offline": True})

    def _refresh(self, session_id: str) -> None:
        with self._lock:
            seq = self._session(session_id).builder.latest_event_seq
        events, detail = self._events_after(session_id, seq), self.port.get_session(session_id)
        with self._lock:
            items = self._apply(self._session(session_id), events, detail)
            if items:
                self._unsent.setdefault(session_id, []).extend(items)

    # --- polling ------------------------------------------------------------------------------

    def tick(self) -> RcTick:
        """Blocking (HTTP); run from a worker thread."""
        result = RcTick()
        listed = self._active()
        for raw in listed:
            session_id = str(raw["id"])
            fingerprint = tuple(raw.get(k) for k in FINGERPRINT)
            with self._lock:
                known = self.sessions.get(session_id)
                if known is not None and known.fingerprint == fingerprint:
                    continue
                seq = known.builder.latest_event_seq if known is not None else None
            lineage_, fresh = None, False
            if seq is None:
                events = self.port.recent_events(session_id, FIRST_LOAD_EVENTS)
                lineage_ = self._kept_lineage(session_id)
                if lineage_ is None:
                    lineage_, fresh = lineage.read(self.port.events_after, session_id, raw), True
            else:
                events = self._events_after(session_id, seq)
            detail = self.port.get_session(session_id)
            with self._lock:
                rc = self.sessions.setdefault(session_id, RcSession(raw=raw))
                if lineage_ is not None:
                    rc.lineage = lineage_
                before = rc.view
                rc.raw, rc.fingerprint = raw, fingerprint
                if items := self._apply(rc, events, detail):
                    result.conversation[session_id] = items
                assert rc.view is not None
                entered = rc.view.needs_attention and (before is None or before.state != rc.view.state)
                if entered and before is not None:  # not on first sight: no alerts for old prompts at startup
                    result.attention.append(session_id)
            result.changed = True
            if fresh and lineage_ is not None:
                self._keep(session_id, lineage_)
        with self._lock:
            for gone in set(self.sessions) - {str(raw["id"]) for raw in listed}:
                del self.sessions[gone]
                result.changed = True
            for session_id, items in self._unsent.items():
                if session_id in self.sessions:
                    result.conversation[session_id] = items + result.conversation.get(session_id, [])
                    result.changed = True
            self._unsent.clear()
            active = {sid: str(rc.raw.get("last_event_at") or "") for sid, rc in self.sessions.items()}
            searches = lineage.to_search(lineage.listed(self.sessions), active)
        with self._lock:
            if self._found:
                self._found, result.changed = False, True
        if searches and (self._searching is None or not self._searching.is_alive()):
            # Reading other sessions' logs can take minutes: never in the poll (the next one says what it found).
            self._searching = threading.Thread(
                target=self._search_copies, args=(searches,), name="rc-lineage", daemon=True
            )
            self._searching.start()
        if not self._backfilled and self.archived is not None:
            self._backfilled = True
            result.changed = self._place_archived() or result.changed
        return result

    def _place_archived(self) -> bool:
        """Blocking (HTTP), once: the archived forks the API still tags with their parent get it."""
        placed = False
        for session_id in self.archived.unplaced("remote_control"):
            try:
                parent = lineage.tagged_parent(self.port.get_session(session_id).get("tags") or [])
            except (NotFound, Unavailable):
                continue  # gone from the API, or not now: left as it is
            if parent and parent != session_id:
                self.archived.place(session_id, parent)
                placed = True
        return placed

    def _kept_lineage(self, session_id: str) -> Lineage | None:
        """Where it came from, as kept (read once, at the first poll)."""
        if self.lineages is None:
            return None
        if self._kept is None:
            try:
                self._kept = self.lineages.load()
            except Exception:
                logger.exception("could not read the lineages kept")
                self._kept = {}
        return self._kept.get(session_id)

    def _keep(self, session_id: str, lineage_: Lineage) -> None:
        if self.lineages is None or not lineage_.complete:
            return
        try:
            self.lineages.save(session_id, lineage_)
            if self._kept is not None:
                self._kept[session_id] = lineage_  # listed again later (unarchived): not read again either
        except Exception:
            logger.exception("could not keep where %s came from", session_id)

    def searched(self, timeout: float | None = None) -> None:
        """Waits for the search of where copies came from, if one is going (tests)."""
        if self._searching is not None:
            self._searching.join(timeout)

    def _search_copies(self, searches: dict[str, list[str]]) -> None:
        """Blocking (HTTP), in its own thread. Places the copies no first message did (`lineage.search`)."""
        try:
            with self._lock:
                firsts = {cid: rc.lineage.first for cid, rc in self.sessions.items() if cid in searches}
                written = {cid: rc.lineage.written for cid, rc in self.sessions.items() if cid in searches}
            found = lineage.search(self.port.events_after, searches, firsts, self.port.events_before, written)
            with self._lock:
                done = []
                for copy_id, parent in found.items():
                    if rc := self.sessions.get(copy_id):
                        rc.lineage = replace(rc.lineage, searched=True, found_in=parent)
                        done.append((copy_id, rc.lineage))
                self._found = self._found or any(found.values())
            for copy_id, searched in done:
                self._keep(copy_id, searched)
        except Exception:
            logger.exception("could not look for where copies came from")

    async def run_loop(self, bus: EventBus, interval: float) -> None:
        logger.info("Remote Control source polling every %ss", interval)
        while True:
            try:
                result = await asyncio.wait_for(asyncio.to_thread(self.tick), timeout=60)
            except TimeoutError:
                logger.warning("Remote Control poll timed out")
            except LoginExpired as exc:
                if not self.login_expired:  # once, not every poll until someone logs in again
                    self.login_expired = True
                    logger.warning("Remote Control poll failed: %s; its sessions stop updating until then", exc)
                    bus.publish("claude-login:expired", None)
            except Unavailable as exc:
                logger.warning("Remote Control poll failed: %s", exc)
            except Exception:
                logger.exception("Remote Control poll failed")
            else:
                if self.login_expired:
                    self.login_expired = False
                    logger.info("Remote Control works again: the Claude login was renewed")
                if result.changed:
                    bus.publish("sessions", None)
                for session_id, items in result.conversation.items():
                    bus.publish(f"conversation:{session_id}", ConversationNews(items))
                for session_id in result.attention:
                    bus.publish(f"attention:{session_id}", None)
            await asyncio.sleep(interval)
