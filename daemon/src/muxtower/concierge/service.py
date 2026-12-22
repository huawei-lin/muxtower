"""The concierge: one session muxtower keeps running for the owner to talk to, on a runtime that can host it
(`launch.py`). It reaches the other sessions through muxtower's MCP tools, with its own session token, as any
session; muxtower tells it when sessions it watches finish a turn or start needing the owner, with a
"[muxtower event #N · time] …" line per event (`events.py`), sent only while it is idle so the line does not land
in the middle of its turn or answer its own prompt."""

import asyncio
import hashlib
import logging
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from muxtower.auth.service import TokenService
from muxtower.concierge.events import Event, render
from muxtower.concierge.lifecycle import RELAUNCH_KEYS, ConciergeStarts
from muxtower.concierge.ports import ConciergeEvents, ConciergeStore, RecordedEvent
from muxtower.config import ConciergeSettings
from muxtower.errors import Conflict, Invalid
from muxtower.infra.bus import EventBus
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.finished import Mark, News, Told, Turns, said
from muxtower.sessions.models import Session
from muxtower.sessions.service import SessionService
from muxtower.teams.heads import events_head
from muxtower.terminal.models import SendInput

logger = logging.getLogger("muxtower.concierge")


def overflow_text(dropped: int) -> tuple[str, str]:
    """The owner's push when events waiting for the concierge were dropped untold: its title and body."""
    return "Concierge events dropped", (
        f"{dropped} event{'s' if dropped != 1 else ''} waited so long for the concierge (not running, or on a "
        "prompt) that the oldest were dropped untold. Newer ones are kept until it is told."
    )


ENABLED_KEY = "concierge.enabled"
TOPIC = "concierge"  # the bus topic a settings change wakes its loop with
ENSURE_SECONDS = 30
SETTLE_SECONDS = 2.0  # let a burst of changes settle before telling the concierge (or starting it again)
SEND_AT_MOST = 20  # events in one message; the concierge asks list_events for older ones
HOLD_SECONDS = 120.0  # how long updates wait for a busy concierge before Claude Code queues them instead


NO_REPLY = hashlib.sha256(b"").hexdigest()[:16]  # how `seen` keeps "no reply"


class ConciergeService:
    def __init__(
        self,
        settings: ConciergeSettings,
        sessions: SessionService,
        directory: SessionDirectory,
        tokens: TokenService,
        store: ConciergeStore,
        events: ConciergeEvents,
        archive: Callable[[str], Any],
        version: str,
        available: Callable[[Runtime], bool] = lambda _runtime: True,
        wanted: Callable[[], bool | None] = lambda: True,
    ) -> None:
        self.settings = settings
        self.sessions = sessions
        self.directory = directory
        self.store = store
        self.events = events
        self.turns = Turns(directory)
        self._looked: dict[str, Mark] = {}  # each watched session's mark, for what of it is not kept on disk
        self.state = store.load()
        self.starts = ConciergeStarts(settings, sessions, directory, tokens, store, self.state, archive, version)
        self.starts.available = available
        # Whether it should run (`concierge.enabled`): True starts it, False (set so: the owner's, an upgrade's,
        # the file's) archives it, None (the computed default false: no signed-in runtime, a node) leaves it as it
        # is. Latched so: what changes by itself (a login lapsing) never ends it (`app.py` concierge_wanted).
        self.wanted = wanted
        self._unwanted: str | None = None  # why it was not started, logged once a cause
        self._held_since: float | None = None  # since when updates wait for a busy concierge
        # The owner told that events were dropped untold (`events_repository.KEEP_UNTOLD`): once until it is told
        # again. Set by the app (a push); unset: logged only.
        self.overflowed: Callable[[str | None, int], None] = lambda session_id, dropped: None
        self._overflow_told = False
        self._changed = False  # a setting it starts with changed: started again once they settle
        self._bus: EventBus | None = None

    @property
    def session_id(self) -> str | None:
        return self.state.session_id

    # --- the session --------------------------------------------------------------------------

    def ensure(self) -> bool:
        """Blocking. Starts the concierge session if it should run and does not; archives it if turned off; True
        when either happened (`lifecycle.py`)."""
        self.starts.pending.retry_cleanup()
        wanted = self.wanted()
        if wanted is False:
            return self.starts.stop()
        if wanted is None:
            running = self.state.session_id
            if running and self.sessions.repo.get(running):
                self.directory.concierge_id = running  # one running stays, and stays the concierge
            elif self._unwanted != "off":
                self._unwanted = "off"
                logger.info("concierge not started: off by default here (no signed-in agent can host it, or a node)")
            return False
        self._unwanted = None
        return self.starts.ensure()

    def setting_changed(self, key: str, _value: object) -> None:
        """A `now` setting changed (`SettingsService.listeners`): one it starts with starts it again, once a
        burst of changes has settled."""
        if key in RELAUNCH_KEYS:
            self._changed = True
        if (key in RELAUNCH_KEYS or key == ENABLED_KEY) and self._bus is not None:
            self._bus.publish(TOPIC, None)  # its loop wakes: started, archived or started again at once

    def _apply_changes(self) -> None:
        if not self._changed:
            return
        self._changed = False
        if self.wanted() and self.state.session_id and self.sessions.repo.get(self.state.session_id):
            self.starts.relaunch("a settings change")

    # --- watching -----------------------------------------------------------------------------

    def watch(self, session_id: str) -> Session:
        if session_id == self.state.session_id:
            raise Invalid("the concierge does not watch itself")
        session = self.directory.get(session_id)
        if session.id not in self.state.watched:
            self.state.watched.append(session.id)
        self.state.names[session.id] = session.name
        self._keep(session.id, self.turns.baseline(session))
        self.store.save(self.state)
        return session

    def unwatch(self, session_id: str) -> None:
        if session_id in self.state.watched:
            self.state.watched.remove(session_id)
        self.state.names.pop(session_id, None)
        self.state.seen.pop(session_id, None)
        self.state.cursors.pop(session_id, None)
        self.state.told.pop(session_id, None)
        self._looked.pop(session_id, None)
        self.store.save(self.state)

    def _mark(self, session_id: str) -> Mark | None:
        """What it was last told of; None: nothing yet. From a version that kept no `told`: by its `seen`."""
        seen = self.state.seen.get(session_id)
        if not seen:
            return None
        told = Told.load(self.state.told.get(session_id))
        if told is None:
            told = Told(reply=seen[1] if len(seen) > 1 and seen[1] != NO_REPLY else None)
        before = self._looked.get(session_id)
        return Mark(seen[0], self.state.cursors.get(session_id), told, before.looked if before else None)

    def _keep(self, session_id: str, mark: Mark) -> bool:
        """Whether what is kept on disk changed."""
        self._looked[session_id] = mark
        seen, told = [mark.state or AgentState.UNKNOWN.value, mark.told.reply or NO_REPLY], mark.told.dump()
        before = (self.state.seen.get(session_id), self.state.told.get(session_id), self.state.cursors.get(session_id))
        self.state.seen[session_id], self.state.told[session_id] = seen, told
        if mark.cursor is not None:
            self.state.cursors[session_id] = mark.cursor
        return before != (seen, told, mark.cursor)

    def _event(
        self, session_id: str, name: str, kind: str, session: Session | None = None, news: News | None = None
    ) -> Event:
        watched_as = self.state.names.get(session_id)
        event = Event(
            number=self.events.next_number(), at=datetime.now().astimezone(), session_id=session_id, name=name,
            watched_as=watched_as if watched_as and watched_as != name else None, kind=kind,
        )  # fmt: skip
        if session is not None and news is not None:
            event.state, event.after, event.latest = session.state.value, news.after, news.latest
        return event

    def _record(self, event: Event) -> str:
        line = render(event)
        dropped = self.events.add(event.number, event.at, event.session_id, line)
        if dropped and not self._overflow_told:  # once per episode: until the concierge is told again
            self._overflow_told = True
            try:
                self.overflowed(self.state.session_id, dropped)
            except Exception:  # noqa: BLE001 - the event is kept; the log says what was dropped
                logger.exception("could not tell the owner concierge events were dropped")
        return line

    def updates(self) -> list[str]:
        """Blocking. Records an event for each watched session that finished a turn, started needing the
        owner, or ended, and returns their lines."""
        lines: list[str] = []
        changed = False
        for session_id in list(self.state.watched):
            session = self.directory.find(session_id)
            if session is None:
                name = self.state.names.get(session_id, session_id)
                lines.append(self._record(self._event(session_id, name, "ended")))
                self.unwatch(session_id)
                continue
            mark = self._mark(session_id)
            if mark is None:
                changed = self._keep(session_id, self.turns.baseline(session)) or changed
                continue
            news = self.turns.news(session, mark)
            changed = self._keep(session_id, mark) or changed
            if news is None:
                continue
            event = self._event(session_id, session.name, news.kind, session, news)
            if news.kind == "needs_owner":
                if pending := session.pending:
                    event.asks = f"{pending.tool_name or ''} {pending.detail or ''}".strip() or None
                    event.options = [(o.key, o.label) for o in pending.options]
            else:
                event.said = said(session, news)
            lines.append(self._record(event))
        if changed:
            self.store.save(self.state)  # what happens while the daemon is down is told after it
        return lines

    def recorded(self, after: int, limit: int = 50) -> list[RecordedEvent]:
        return self.events.after(after, limit)

    def deliver(self) -> None:
        """Blocking. Sends the events not yet told as one message, once the concierge is idle: not in the
        middle of its turn (or, after HOLD_SECONDS, queued by Claude Code) and never while it shows a prompt.
        Until then they wait on disk, also across restarts."""
        waiting = self.events.undelivered()
        if not waiting:
            self._held_since = None
            return
        if self._held_since is None:
            self._held_since = time.monotonic()
        concierge = self.directory.find(self.state.session_id) if self.state.session_id else None
        if concierge is None or concierge.needs_attention:
            return
        if concierge.state == AgentState.BUSY and time.monotonic() - self._held_since < HOLD_SECONDS:
            return
        # Remote Control takes the message whole; typed into a terminal, a newline would send it early.
        lines = [e.line for e in waiting[-SEND_AT_MOST:]]
        if (skipped := len(waiting) - SEND_AT_MOST) > 0:
            since, until = waiting[0].number - 1, waiting[skipped - 1].number
            lines.insert(0, f"{events_head()} {skipped} earlier: list_events(after={since}) up to #{until}")
        # Never so (a session's words go in quoted, on one line: `events.quoted`), but each event is checked as any
        # relay's text is: one refused is dropped with those before it, logged, still there for list_events, and
        # the ones after it go next time (`sessions/shell_prefix.py`).
        for event in waiting:
            try:
                self.directory.refuse_unowned_text(concierge, event.line)
            except Conflict as exc:
                logger.warning("events up to #%s not typed into the concierge: %s", event.number, exc)
                self.events.mark_delivered(event.number)
                return
        text = ("\n" if concierge.remote_id else " | ").join(lines)
        try:
            self.directory.send_input(concierge.id, SendInput(text=text, enter=True), push=True)
        except Conflict as exc:
            logger.warning("could not tell the concierge: %s", exc)
            return
        self.events.mark_delivered(waiting[-1].number)
        self._held_since = None
        self._overflow_told = False

    def _tell(self) -> None:
        self._apply_changes()
        self.updates()
        self.deliver()

    async def run_loop(self, bus: EventBus) -> None:
        self._bus = bus
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe(TOPIC, queue)
        bus.subscribe("sessions", queue)
        bus.subscribe("attention:*", queue)
        while True:
            try:
                if await asyncio.to_thread(self.ensure):
                    bus.publish("sessions", None)
            except Exception:
                logger.exception("could not start the concierge")
            try:
                await asyncio.wait_for(queue.get(), timeout=ENSURE_SECONDS)
            except TimeoutError:
                try:  # events held for a busy concierge, or left from before a restart; a reply with no turn yet
                    if any(mark.held for mark in self._looked.values()):
                        await asyncio.to_thread(self.updates)
                    await asyncio.to_thread(self.deliver)
                except Exception:
                    logger.exception("concierge update failed")
                continue
            await asyncio.sleep(SETTLE_SECONDS)
            while not queue.empty():
                queue.get_nowait()
            try:
                await asyncio.to_thread(self._tell)
            except Exception:
                logger.exception("concierge update failed")
