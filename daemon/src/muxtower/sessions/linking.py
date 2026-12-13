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
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar
from urllib.parse import urlsplit

from muxtower.errors import Conflict, NotFound, NotSent, Unavailable
from muxtower.hooks.linked import LinkedEvent, LinkedKind
from muxtower.infra.listeners import owns, wait_for_listener
from muxtower.sessions.ports import SessionRecord
from muxtower.sources.linked import LINKED_PROTOCOLS
from muxtower.sources.opencode.actions import ANSWERED_ELSEWHERE
from muxtower.sources.opencode.link import NOT_LINKED, LinkState, ServerLink
from muxtower.sources.opencode.ports import Event, LinkedActions, ServerPort, Tracker
from muxtower.terminal.models import ImageInput
from muxtower.terminal.ports import TmuxPort

if TYPE_CHECKING:  # the service holds the linker
    from muxtower.sessions.service import SessionService

logger = logging.getLogger("muxtower.linked")
T = TypeVar("T")
TURN_START_SECONDS = 30.0  # a message sent, the next waits this long at most for the turn it starts


class NoConversation(Conflict):
    """A message for a linked pane whose agent has no conversation open yet: nothing was sent."""


@dataclass
class _Linked:
    link: ServerLink
    tracker: Tracker
    actions: LinkedActions
    # Held while its tracker is read or changed (its link's thread, a request's); across a network call only
    # in a resync, never while an answer or a message is sent.
    lock: threading.Lock = field(default_factory=threading.Lock)


class Linker:
    def __init__(
        self, sessions: "SessionService", tmux: TmuxPort, publish: Callable[[str], None],
        wake: Callable[[], None] = lambda: None, proc: Path = Path("/proc"), threads: bool = True,
    ) -> None:  # fmt: skip
        self.sessions, self.tmux, self.publish, self.wake, self.proc = sessions, tmux, publish, wake, proc
        self.threads = threads  # off in tests: each step runs in the caller's thread
        self._links: dict[str, _Linked] = {}
        # Sessions sent a message whose turn has not started yet, and since when: the next waits for it.
        self._sent: dict[str, float] = {}
        self.clock = time.monotonic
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
        guard = threading.Lock()

        def owner(port: int) -> bool:  # asked before every connect: the pane may be another process by then
            pid = self._pane_pid(record)
            return bool(pid) and owns(port, pid, self.proc)

        link = ServerLink(
            session_id, port, server.username, password, protocol, owner=owner,
            on_event=lambda event: self._event(session_id, tracker, guard, event),
            on_state=lambda state: self._state(session_id, tracker, guard, state),
            resync=lambda client: self._resync(session_id, tracker, guard, client),
        )  # fmt: skip
        with self._lock:
            old = self._links.pop(session_id, None)
            self._links[session_id] = _Linked(link, tracker, protocol.actions(), guard)
        if old is not None:
            old.link.close()
        if self.threads:
            link.start()

    # --- what a link says ----------------------------------------------------------------------------------------

    def _event(self, session_id: str, tracker: Tracker, guard: threading.Lock, event: Event) -> None:
        with guard:
            said = tracker.event(event)
        for linked in said:
            self._apply(session_id, tracker, guard, linked)

    def _resync(self, session_id: str, tracker: Tracker, guard: threading.Lock, client: ServerPort) -> None:
        """Blocking. Holds the tracker's lock while it reads the server (a resync's few reads, each 5 s at most):
        what is answered meanwhile waits for it, and so sees what it found."""
        with guard:
            said = tracker.resync(client)
        for linked in said:
            self._apply(session_id, tracker, guard, linked)

    def _state(self, session_id: str, tracker: Tracker, guard: threading.Lock, state: LinkState) -> None:
        if state in (LinkState.DOWN, LinkState.CLOSED):
            with guard:
                tracker.reset()
            if self.sessions.apply_linked(session_id, None) is not None:
                self.publish("sessions")
                self.wake()

    def _apply(self, session_id: str, tracker: Tracker, guard: threading.Lock, event: LinkedEvent) -> None:
        if event.kind != LinkedKind.TURN_ENDED:
            self._sent.pop(session_id, None)  # the turn a message started began (or it asks something)
        entered = self.sessions.apply_linked(session_id, event)
        if entered is None:
            return  # no longer a session of ours
        with guard:
            news = entered and tracker.pushes(event)
        if news:
            self.publish(f"attention:{session_id}")
        self.publish("sessions")
        self.wake()

    # --- what muxtower does there (`sessions/directory.py`) ---------------------------------------------------------

    def _up(self, session_id: str) -> _Linked | None:
        with self._lock:
            linked = self._links.get(session_id)
        return linked if linked is not None and linked.link.state == LinkState.UP else None

    def linked(self, session_id: str) -> bool:
        """Whether its pane's link is up: what it is sent goes to the server, not the pane."""
        return self._up(session_id) is not None

    def answers_for(self, session_id: str) -> bool:
        """Whether its pane's server holds the request the session waits on."""
        linked = self._up(session_id)
        if linked is None:
            return False
        with linked.lock:
            return linked.tracker.shown_request() is not None

    def _request(self, session_id: str) -> tuple[_Linked, str]:
        linked = self._up(session_id)
        if linked is None:
            raise Unavailable(NOT_LINKED)
        with linked.lock:
            request = linked.tracker.shown_request()
        if request is None:
            raise Conflict(ANSWERED_ELSEWHERE)
        return linked, request

    def approve(self, session_id: str, option: str | None, answers: list[list[str]] | None) -> str | None:
        """Blocking. Answers the request its session waits on, as the server lists it now; the option answered."""
        linked, request = self._request(session_id)
        return self._answering(
            session_id, linked, request, lambda c: linked.actions.approve(c, request, option, answers)
        )

    def deny(self, session_id: str) -> None:
        linked, request = self._request(session_id)
        self._answering(session_id, linked, request, lambda c: linked.actions.deny(c, request))

    def _answering(self, session_id: str, linked: _Linked, request: str, action: Callable[[ServerPort], T]) -> T:
        try:
            done = linked.link.call(action)
        except Conflict:  # answered where it runs: say so, and read its state again
            with linked.lock:
                linked.tracker.forget(request)
            self._read_again(session_id, linked)
            raise
        with linked.lock:
            linked.tracker.forget(request)  # its reply event says it too; not shown again meanwhile
        return done

    def _read_again(self, session_id: str, linked: _Linked) -> None:
        try:
            linked.link.call(lambda client: self._resync(session_id, linked.tracker, linked.lock, client))
        except (Unavailable, Conflict, NotFound) as exc:  # the next event or connect says it instead
            logger.info("session %s: could not read its server again: %s", session_id, exc)

    def interrupt(self, session_id: str) -> bool:
        """Blocking. Stops its working session's turn, if one works; whether one did."""
        linked = self._up(session_id)
        if linked is None:
            raise Unavailable(NOT_LINKED)
        with linked.lock:
            busy = linked.tracker.busy_session()
        if busy is None:
            return False
        linked.link.call(lambda client: linked.actions.abort(client, busy))
        return True

    def prompt(self, session_id: str, text: str, images: list[ImageInput] | None) -> None:
        """Blocking. A message to the session its pane shows (a new one when it has none yet: OpenCode starts it)."""
        linked = self._up(session_id)
        if linked is None:
            raise NotSent(NOT_LINKED)
        with linked.lock:
            current = linked.tracker.current
        if current is None:
            raise NoConversation("its agent has no conversation open yet: type the first message in its terminal")
        linked.link.call(lambda client: linked.actions.prompt(client, current, text, images))
        self._sent[session_id] = self.clock()

    def takes_message(self, session_id: str) -> bool:
        """Whether a message may go now: no message sent before it still waits for its turn to start (or has
        waited `TURN_START_SECONDS`, when the server never started one)."""
        sent = self._sent.get(session_id)
        return sent is None or self.clock() - sent > TURN_START_SECONDS

    def current(self, session_id: str) -> str | None:
        """The agent's own session its pane shows, as its server says."""
        with self._lock:
            linked = self._links.get(session_id)
        if linked is None:
            return None
        with linked.lock:
            return linked.tracker.current

    # --- ending --------------------------------------------------------------------------------------------------

    def close(self, session_id: str) -> None:
        self._sent.pop(session_id, None)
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
