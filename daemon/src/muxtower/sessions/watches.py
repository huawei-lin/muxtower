"""Watching a session from another session (MCP `watch_session` by any session but the concierge, which has
its own): the watcher is told, as a `[muxtower event #N · time]` line like the concierge's, when the watched
session finishes a turn, starts needing the owner, or ends. Events wait while the watcher shows a prompt
(typing then would answer it), like a task, and a while (HOLD_SECONDS) for a turn of its own to end; a
watcher that ended or was archived watches nothing more.

Kept in memory: after a restart a session watches again by calling watch_session."""

import asyncio
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from muxtower.concierge.events import Event, render, tell
from muxtower.errors import Conflict, Invalid
from muxtower.infra.bus import EventBus
from muxtower.runtimes.models import AgentState
from muxtower.sessions.directory import SessionDirectory, by_remote_control
from muxtower.sessions.finished import Mark, Turns
from muxtower.sessions.models import Session
from muxtower.terminal.models import SendInput

if TYPE_CHECKING:
    from muxtower.teams.releases import Releases

logger = logging.getLogger("muxtower.watches")

KEEP = 100  # events kept per watcher, for list_events
SETTLE_SECONDS = 1.0
HOLD_SECONDS = 120.0  # how long events wait for one that works before they are typed in for its agent to queue
LOOK_AGAIN_SECONDS = 30.0  # for a reply whose turn has no evidence yet (`finished.py`), when nothing else changes


@dataclass
class Watched:
    name: str
    mark: Mark


@dataclass
class Told:
    number: int
    line: str
    delivered: bool = False


@dataclass
class Watcher:
    watched: dict[str, Watched] = field(default_factory=dict)
    events: deque[Told] = field(default_factory=lambda: deque(maxlen=KEEP))
    held_since: float | None = None  # since when events have waited to be told


def send_event(directory: SessionDirectory, releases: "Releases | None", to: Session, text: str) -> bool:
    """Blocking. Typed in, once its screen, looked at right before, shows no dialog: one can be up that no hook told
    of and no capture has seen yet. To a session whose last turn failed, only as the one message that is due to it
    (`teams/releases.py`). False: not now."""
    body = SendInput(text=text, enter=True)
    if to.state != AgentState.ERROR:
        if by_remote_control(to):
            directory.send_input(to.id, body, push=True)
            return True
        return directory.send_if_no_dialog(to.id, body)
    return releases is not None and releases.through(
        to, lambda: directory.send_if_no_dialog(to.id, body.model_copy(update={"after_error": True}))
    )


class SessionWatches:
    def __init__(self, directory: SessionDirectory) -> None:
        self.directory = directory
        self.turns = Turns(directory)
        self.releases: Releases | None = None  # when one whose last turn failed is told (set by the app)
        self._lock = threading.Lock()
        self._watchers: dict[str, Watcher] = {}
        self._number = 0

    def watch(self, watcher: str, session_id: str) -> Session:
        if watcher == session_id:
            raise Invalid("a session does not watch itself")
        session = self.directory.get(session_id)
        mark = self.turns.baseline(session)
        with self._lock:
            w = self._watchers.setdefault(watcher, Watcher())
            w.watched[session.id] = Watched(session.name, mark)
        return session

    def unwatch(self, watcher: str, session_id: str) -> bool:
        """Whether it was watched here."""
        with self._lock:
            w = self._watchers.get(watcher)
            return bool(w and w.watched.pop(session_id, None))

    def forget(self, watcher: str) -> None:
        with self._lock:
            self._watchers.pop(watcher, None)

    def recorded(self, watcher: str, after: int, limit: int = 50) -> list[Told]:
        with self._lock:
            w = self._watchers.get(watcher)
            return [t for t in (w.events if w else []) if t.number > after][:limit]

    def _tell(self, w: Watcher, event: Event) -> None:
        w.events.append(Told(event.number, render(event)))

    def _event(self, session_id: str, watched: Watched, kind: str, session: Session | None = None) -> Event:
        self._number += 1
        name = session.name if session else watched.name
        return Event(
            number=self._number, at=datetime.now().astimezone(), session_id=session_id, name=name,
            watched_as=watched.name if watched.name != name else None, kind=kind,
        )  # fmt: skip

    def updates(self) -> None:
        """Blocking. An event for each watched session that finished a turn, started needing the owner, or
        ended."""
        with self._lock:
            watchers = {k: v for k, v in self._watchers.items() if v.watched}
        for w in watchers.values():
            for session_id, watched in list(w.watched.items()):
                session = self.directory.find(session_id)
                if session is None or session.archived_at:
                    self._tell(w, self._event(session_id, watched, "ended"))
                    w.watched.pop(session_id, None)
                    continue
                news = self.turns.news(session, watched.mark)
                if news is None:
                    continue
                self._tell(w, tell(self._event(session_id, watched, news.kind, session), session, news))

    @property
    def _holding(self) -> bool:
        with self._lock:
            return any(
                any(watched.mark.held for watched in w.watched.values()) or any(not t.delivered for t in w.events)
                for w in self._watchers.values()
            )

    def waits_for(self, watcher: str) -> bool:
        """Whether events wait to be told to it."""
        with self._lock:
            w = self._watchers.get(watcher)
            return w is not None and any(not t.delivered for t in w.events)

    def deliver(self) -> None:
        """Blocking. Each watcher's untold events as one message, once it shows no prompt and is not in the middle of
        its turn (that at most HOLD_SECONDS: one that works on and on is told too); a watcher that ended or was
        archived is forgotten."""
        with self._lock:
            watchers = dict(self._watchers)
        for watcher_id, w in watchers.items():
            waiting = [t for t in w.events if not t.delivered]
            watcher = self.directory.find(watcher_id)
            if watcher is None or watcher.archived_at:
                self.forget(watcher_id)
                continue
            if not waiting:
                w.held_since = None
                continue
            if w.held_since is None:
                w.held_since = time.monotonic()
            if watcher.on_prompt:
                continue
            if watcher.state == AgentState.BUSY and time.monotonic() - w.held_since < HOLD_SECONDS:
                continue
            # Never so (its lines quote a session's words on one line), but each is checked as any relay's text
            # is: one refused is dropped with those before it, logged; the ones after it go next time.
            refused = None
            for i, t in enumerate(waiting):
                try:
                    self.directory.refuse_unowned_text(watcher, t.line)
                except Conflict as exc:
                    refused = i
                    logger.warning("events not typed into %s: %s", watcher_id, exc)
                    break
            if refused is not None:
                for t in waiting[: refused + 1]:
                    t.delivered = True
                continue
            text = ("\n" if watcher.remote_id else " | ").join(t.line for t in waiting)
            try:
                if not send_event(self.directory, self.releases, watcher, text):
                    continue
            except Exception as exc:  # noqa: BLE001 - tried again on the next change
                logger.warning("could not tell %s about the sessions it watches: %s", watcher_id, exc)
                continue
            for t in waiting:
                t.delivered = True
            w.held_since = None

    async def run_loop(self, bus: EventBus) -> None:
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("sessions", queue)
        bus.subscribe("attention:*", queue)
        while True:
            try:
                await asyncio.wait_for(queue.get(), LOOK_AGAIN_SECONDS if self._holding else None)
            except TimeoutError:
                pass
            await asyncio.sleep(SETTLE_SECONDS)
            while not queue.empty():
                queue.get_nowait()
            try:
                await asyncio.to_thread(self.updates)
                await asyncio.to_thread(self.deliver)
            except Exception:
                logger.exception("could not tell watchers")
