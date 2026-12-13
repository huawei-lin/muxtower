"""Links each pane whose runtime declares `[server]` to its agent's own server (`sources/linked.py`): found once
the pane listens, kept in a link file, relinked after a restart, closed when the pane ends.

At launch the session service makes a new password (`secrets`, never reused: not across launches, not by a
relaunch of the same session), hands it to the agent through the launch file, and the linker waits for the pane's
own process family to listen on 127.0.0.1 (`infra/listeners.py`). No listener in time: the pane runs unlinked
(its screen rules), logged. A listener: its port and password go into the link file, and the link starts.

What the link says goes through the protocol's tracker into `SessionService.apply_linked`, as a hook's would;
the link going down withdraws it. Attention is pushed once per request (`Tracker.pushes`)."""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from muxtower.hooks.linked import LinkedEvent
from muxtower.infra.listeners import owns, wait_for_listener
from muxtower.sessions.ports import SessionRecord
from muxtower.sources.linked import LINKED_PROTOCOLS
from muxtower.sources.opencode.link import LinkState, ServerLink
from muxtower.sources.opencode.ports import Event, ServerPort, Tracker
from muxtower.terminal.ports import TmuxPort

if TYPE_CHECKING:  # the service holds the linker
    from muxtower.sessions.service import SessionService

logger = logging.getLogger("muxtower.linked")


@dataclass
class _Linked:
    link: ServerLink
    tracker: Tracker


class Linker:
    def __init__(
        self, sessions: "SessionService", tmux: TmuxPort, publish: Callable[[str], None],
        wake: Callable[[], None] = lambda: None, proc: Path = Path("/proc"), threads: bool = True,
    ) -> None:  # fmt: skip
        self.sessions, self.tmux, self.publish, self.wake, self.proc = sessions, tmux, publish, wake, proc
        self.threads = threads  # off in tests: each step runs in the caller's thread
        self._links: dict[str, _Linked] = {}
        self._lock = threading.Lock()
        own = urlsplit(sessions.config.local_url).port
        self.refused = {own} if own else set()  # muxtower's own port is never a pane's server

    # --- starting ----------------------------------------------------------------------------------------------

    def launched(self, record: SessionRecord, password: str) -> None:
        """A pane just started with `password` for its server: link it once it listens."""
        self._run(lambda: self._first(record, password), f"listen-{record.id[:12]}")

    def _first(self, record: SessionRecord, password: str) -> None:
        pane_pid = self._pane_pid(record)
        port = wait_for_listener(pane_pid, self.refused, proc=self.proc) if pane_pid else None
        if port is None:
            logger.warning("session %s: %s did not listen; this session is not linked", record.id, record.runtime)
            return
        self.sessions.link_files.save(record.id, port, password)
        self._start(record, port, password)

    def relink(self) -> int:
        """Blocking. Links the live panes that have a link file again (after a restart); how many."""
        linked = 0
        for record in self.sessions.repo.list():
            runtime = self.sessions.runtime_of(record)
            if record.interrupted_at or runtime is None or runtime.config.server is None or record.id in self._links:
                continue
            if (found := self.sessions.link_files.load(record.id)) is not None:
                self._start(record, found.port, found.password)
                linked += 1
        return linked

    def _start(self, record: SessionRecord, port: int, password: str) -> None:
        runtime = self.sessions.runtime_of(record)
        server = runtime.config.server if runtime else None
        if server is None:
            return
        protocol = LINKED_PROTOCOLS[server.protocol]
        tracker = protocol.tracker()
        session_id = record.id

        def owner(port: int) -> bool:  # asked before every connect: the pane may be another process by then
            pid = self._pane_pid(record)
            return bool(pid) and owns(port, pid, self.proc)

        link = ServerLink(
            session_id, port, server.username, password, protocol, owner=owner,
            on_event=lambda event: self._event(session_id, tracker, event),
            on_state=lambda state: self._state(session_id, tracker, state),
            resync=lambda client: self._resync(session_id, tracker, client),
        )  # fmt: skip
        with self._lock:
            old = self._links.pop(session_id, None)
            self._links[session_id] = _Linked(link, tracker)
        if old is not None:
            old.link.close()
        if self.threads:
            link.start()

    # --- what a link says ----------------------------------------------------------------------------------------

    def _event(self, session_id: str, tracker: Tracker, event: Event) -> None:
        for linked in tracker.event(event):
            self._apply(session_id, tracker, linked)

    def _resync(self, session_id: str, tracker: Tracker, client: ServerPort) -> None:
        for linked in tracker.resync(client):
            self._apply(session_id, tracker, linked)

    def _state(self, session_id: str, tracker: Tracker, state: LinkState) -> None:
        if state in (LinkState.DOWN, LinkState.CLOSED):
            tracker.reset()
            if self.sessions.apply_linked(session_id, None) is not None:
                self.publish("sessions")
                self.wake()

    def _apply(self, session_id: str, tracker: Tracker, event: LinkedEvent) -> None:
        entered = self.sessions.apply_linked(session_id, event)
        if entered is None:
            return  # no longer a session of ours
        if entered and tracker.pushes(event):
            self.publish(f"attention:{session_id}")
        self.publish("sessions")
        self.wake()

    def current(self, session_id: str) -> str | None:
        """The agent's own session its pane shows, as its server says."""
        with self._lock:
            linked = self._links.get(session_id)
        return linked.tracker.current if linked else None

    # --- ending --------------------------------------------------------------------------------------------------

    def close(self, session_id: str) -> None:
        with self._lock:
            linked = self._links.pop(session_id, None)
        if linked is not None:
            linked.link.close()

    def close_all(self) -> None:
        with self._lock:
            links, self._links = list(self._links.values()), {}
        for linked in links:
            linked.link.close()

    def _pane_pid(self, record: SessionRecord) -> int:
        if record.pane is None:
            return 0
        try:
            panes = self.tmux.list_panes(record.pane.socket)
        except Exception:  # noqa: BLE001 - no tmux answer: no pane to link
            return 0
        return next((p.pid for p in panes if p.pane_id == record.pane.pane_id), 0)

    def _run(self, work: Callable[[], None], name: str) -> None:
        if not self.threads:
            work()
            return

        def guarded() -> None:
            try:
                work()
            except Exception:  # a link that cannot start leaves its pane unlinked, never the daemon down
                logger.exception("linking failed")

        threading.Thread(target=guarded, name=name, daemon=True).start()
