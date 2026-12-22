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
from muxtower.sessions.models import Conversation, ConversationNews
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
STREAM_SECONDS = 0.25  # streamed text reaches the bus at most this often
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
        news: Callable[[str, ConversationNews], None] = lambda topic, news: None,
    ) -> None:  # fmt: skip
        self.sessions, self.tmux, self.publish, self.wake, self.proc = sessions, tmux, publish, wake, proc
        self.news = news  # `conversation:<session id>` on the bus
        self._streamed: dict[str, tuple[float, threading.Timer | None]] = {}  # last frame, one waiting
        self.threads = threads  # off in tests: each step runs in the caller's thread
        self._links: dict[str, _Linked] = {}
        # Sessions sent a message whose turn has not started yet, and since when: the next waits for it.
        self._sent: dict[str, float] = {}
        # Panes whose TUI was sent a slash command: it may have switched session (/new, /sessions) without a
        # word to the server, so messages are typed there too until the server shows activity again.
        self._via_terminal: set[str] = set()
        # Panes just launched whose server has not listened yet (`_first`): their conversation is offered already.
        self._waiting: set[str] = set()
        self.clock = time.monotonic
        self._lock = threading.Lock()
        own = urlsplit(sessions.config.local_url).port
        self.refused = {own} if own else set()  # muxtower's own port is never a pane's server

    # --- starting ----------------------------------------------------------------------------------------------

    def launched(self, record: SessionRecord, password: str) -> None:
        """A pane just started with `password` for its server: link it once it listens."""
        with self._lock:
            self._waiting.add(record.id)
        self._run(lambda: self._first(record, password), f"listen-{record.id[:12]}")

    def _first(self, record: SessionRecord, password: str) -> None:
        try:
            pane_pid = self._pane_pid(record)
            port = wait_for_listener(pane_pid, self.refused, proc=self.proc) if pane_pid else None
            if port is None:
                logger.warning("session %s: %s did not listen; this session is not linked", record.id, record.runtime)
                return
            self.sessions.link_files.save(record.id, port, password)
            self._start(record, port, password)
        finally:
            with self._lock:
                self._waiting.discard(record.id)
            self.publish("sessions")  # linked, or not to be: what it offers changed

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
        if record.agent_id:  # what an earlier link to this pane's server said it showed (never another pane's)
            tracker.adopt(record.agent_id)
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
            before = tracker.activity
            said = tracker.event(event)
            active = tracker.activity != before
        if active:
            self._via_terminal.discard(session_id)  # it says which session works now: over the link again
        for linked in said:
            self._apply(session_id, tracker, guard, linked)
        if tracker.want_load:  # switched to another session: its conversation is read (this link's thread)
            with self._lock:
                linked_now = self._links.get(session_id)
            if linked_now is not None and linked_now.tracker is tracker:
                try:
                    linked_now.link.call(lambda client: self._load(tracker, guard, client))
                except (Unavailable, Conflict, NotFound) as exc:  # read at the next resync instead
                    logger.info("session %s: its conversation could not be read: %s", session_id, exc)
        self._publish_news(session_id, tracker, guard)

    def _know(self, session_id: str, agent_id: str | None) -> None:
        """The agent's own id of the conversation its pane shows (`SessionRecord.agent_id`): what its archive reads
        once the pane has ended, and what resumes it. Each one it showed is kept as the session's, the one it
        replaces too (a pane linked before they were kept: its old one after a /new), in `session_agent_ids`, never
        as Remote Control's: its token usage goes on being counted after a /new or a switch."""
        record = self.sessions.repo.get(session_id)
        if agent_id and record is not None and record.agent_id != agent_id:
            replaced = record.agent_id
            record.agent_id = agent_id
            self.sessions.repo.upsert(record)
            self.sessions.repo.note_agent_ids(session_id, [a for a in (replaced, agent_id) if a])

    def _load(self, tracker: Tracker, guard: threading.Lock, client: ServerPort) -> None:
        with guard:
            tracker.load(client)

    def _publish_news(self, session_id: str, tracker: Tracker, guard: threading.Lock, now: bool = False) -> None:
        """Its new items on the bus; more of a streaming reply at most every `STREAM_SECONDS` (the rest waits)."""
        with guard:
            if tracker.current != self.sessions.live_of(session_id).linked_id:
                self.sessions.live_of(session_id).linked_id = tracker.current  # `Session.remote_id`
                self._know(session_id, tracker.current)
                self.publish("sessions")
            any_news, streamed_only = tracker.has_news()
            if not any_news:
                return
            last, waiting = self._streamed.get(session_id, (0.0, None))
            wait = STREAM_SECONDS - (self.clock() - last)
            if streamed_only and not now and wait > 0:
                if waiting is None:
                    timer = threading.Timer(wait, lambda: self._publish_news(session_id, tracker, guard, now=True))
                    timer.daemon = True
                    self._streamed[session_id] = (last, timer)
                    timer.start()
                return
            if waiting is not None:
                waiting.cancel()
            thread, items, _ = tracker.take_news()
            self._streamed[session_id] = (self.clock(), None)
            if items:  # under its guard: the app replaces an item by its seq, so a frame late is one gone back
                self.news(f"conversation:{session_id}", ConversationNews(items, thread))

    def _resync(self, session_id: str, tracker: Tracker, guard: threading.Lock, client: ServerPort) -> None:
        """Blocking. Holds the tracker's lock while it reads the server (a resync's few reads, each 5 s at most):
        what is answered meanwhile waits for it, and so sees what it found."""
        with guard:
            said = tracker.resync(client)
        for linked in said:
            self._apply(session_id, tracker, guard, linked, resync=True)
        self._publish_news(session_id, tracker, guard, now=True)

    def _state(self, session_id: str, tracker: Tracker, guard: threading.Lock, state: LinkState) -> None:
        if state in (LinkState.DOWN, LinkState.CLOSED):
            with guard:
                tracker.reset()
            if self.sessions.apply_linked(session_id, None) is not None:
                self.publish("sessions")
                self.wake()

    def _apply(
        self, session_id: str, tracker: Tracker, guard: threading.Lock, event: LinkedEvent, *, resync: bool = False
    ) -> None:
        if event.kind != LinkedKind.TURN_ENDED:
            self._sent.pop(session_id, None)  # the turn a message started began (or it asks something)
        entered = self.sessions.apply_linked(session_id, event, resync=resync)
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

    def _request(self, session_id: str, expected: str | None) -> tuple[_Linked, str]:
        """Its link and the request its session waits on: Conflict when none waits, or another than `expected`
        (the one the owner saw was answered at the terminal, and the next came up)."""
        linked = self._up(session_id)
        if linked is None:
            raise NotSent(NOT_LINKED)
        with linked.lock:
            request = linked.tracker.shown_request()
        if request is None or (expected is not None and request != expected):
            raise Conflict(ANSWERED_ELSEWHERE)
        return linked, request

    def approve(
        self, session_id: str, option: str | None, answers: list[list[str]] | None, expected: str | None = None,
        typed: list[str | None] | None = None,
    ) -> str | None:  # fmt: skip
        """Blocking. Answers the request its session waits on (`expected`, when given), as the server lists it
        now; the option answered."""
        linked, request = self._request(session_id, expected)
        return self._answering(
            session_id, linked, request, lambda c: linked.actions.approve(c, request, option, answers, typed)
        )

    def deny(self, session_id: str, expected: str | None = None) -> None:
        linked, request = self._request(session_id, expected)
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

    def offers_conversation(self, session_id: str) -> bool:
        """Whether its conversation view is offered: its pane is linked (up, or reconnecting) or still waiting for its
        server to listen; its agent's session may not exist yet (a fresh TUI, before its first message): it is then
        empty. False once its server never listened: its screen only, as any pane."""
        with self._lock:
            return session_id in self._links or session_id in self._waiting

    def knew(self, session_id: str) -> bool:
        """Blocking (its link file). Whether its pane was ever linked or about to be: linked now, waiting for its
        server, or a link file kept. Then no session id means it had no conversation, not that none was told."""
        with self._lock:
            if session_id in self._links or session_id in self._waiting:
                return True
        return self.sessions.link_files.load(session_id) is not None

    def has_conversation(self, session_id: str) -> bool:
        """Its pane shows a session of its agent's (None yet: a fresh TUI, before its first message)."""
        linked = self._up(session_id)
        if linked is None:
            return False
        with linked.lock:
            return linked.tracker.current is not None

    def typed(self, session_id: str) -> None:
        """A message went into its pane's terminal (the first, which starts its agent's session): the next
        waits for that turn as for one sent over the link (`takes_message`)."""
        self._sent[session_id] = self.clock()

    def typed_slash(self, session_id: str) -> None:
        """A slash command went into its TUI (`slash_via_terminal`): until its server shows activity, messages
        go there too, not to the session the link knew (/new, /sessions switch it unseen)."""
        self._via_terminal.add(session_id)

    def via_terminal(self, session_id: str) -> bool:
        return session_id in self._via_terminal

    def takes_message(self, session_id: str) -> bool:
        """Whether a message may go now: no message sent before it still waits for its turn to start (or has
        waited `TURN_START_SECONDS`, when the server never started one)."""
        sent = self._sent.get(session_id)
        return sent is None or self.clock() - sent > TURN_START_SECONDS

    def conversation(self, session_id: str, after: int, limit: int) -> Conversation | None:
        """Its pane's conversation as its server said it, while linked (and after, until the pane ends); None
        when it has none."""
        with self._lock:
            linked = self._links.get(session_id)
        if linked is None:
            return None
        with linked.lock:
            thread, items, latest = linked.tracker.conversation(after, limit)
            numbering = linked.tracker.numbering
        if thread is None:
            return None
        return Conversation(session_id=session_id, items=items, latest_seq=latest, thread=thread, numbering=numbering)

    def image(self, session_id: str, seq: int, index: int) -> str | None:
        with self._lock:
            linked = self._links.get(session_id)
        if linked is None:
            return None
        with linked.lock:
            return linked.tracker.image(seq, index)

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
        self._via_terminal.discard(session_id)
        _, waiting = self._streamed.pop(session_id, (0.0, None))
        if waiting is not None:
            waiting.cancel()
        with self._lock:
            linked = self._links.pop(session_id, None)
            self._waiting.discard(session_id)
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
        return next((p.pid for p in panes if not p.dead and p.pane_id == record.pane.pane_id), 0)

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
