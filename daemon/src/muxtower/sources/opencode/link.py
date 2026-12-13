"""One pane's link to its agent's server (`sources/linked.py`): a thread of its own that connects, follows the
event stream and connects again when it drops.

Before credentials are sent, on every connect (the first, each reconnect, each relink after a restart), the
listener on the link's port is checked to be the pane's own (`owner`, `infra/listeners.py`): a port that another
process listens on now drops the link for good, logged without the password; the pane then runs on its screen
rules. Each connect probes the server's health, opens the stream, then resyncs (`resync`, given the client, with
the stream already open so nothing that happens meanwhile is missed) before the stream's events are passed on.
A stream that drops, or stays silent past its heartbeat timeout, is down: backoff 1, 2, 4, 8, then 15 s.

The password is in the link's memory only: its repr, its log lines and its errors say the session and the port."""

import logging
import threading
from collections.abc import Callable
from enum import StrEnum
from typing import TypeVar

from muxtower.errors import Conflict, NotFound, NotSent, Unavailable
from muxtower.sources.linked import LinkedProtocol
from muxtower.sources.opencode.ports import Event, Resync, ServerPort

logger = logging.getLogger("muxtower.linked")
BACKOFF = (1.0, 2.0, 4.0, 8.0, 15.0)  # seconds before each attempt after a drop; the last repeats
STARTING_TRIES = 3  # tries (over about 3 s) a link that was never up says nothing of: its agent is starting
HEALTH = "/global/health"
CLOSE_SECONDS = 2.0
NOT_LINKED = "the agent's server is not linked now"
T = TypeVar("T")


class LinkState(StrEnum):
    CONNECTING = "connecting"
    UP = "up"  # the stream is open and resynced: what the server says is the session's state
    DOWN = "down"  # dropped: trying again; the screen rules apply meanwhile
    CLOSED = "closed"  # closed, or refused for good (not the pane's listener)


def _ignore(*_: object) -> None:
    return None


class ServerLink:
    def __init__(
        self, session_id: str, port: int, username: str, password: str, protocol: LinkedProtocol,
        owner: Callable[[int], bool], on_event: Callable[[Event], None],
        on_state: Callable[[LinkState], None] = _ignore, resync: Callable[[ServerPort], None] = _ignore,
    ) -> None:  # fmt: skip
        self.session_id, self.port, self.protocol = session_id, port, protocol
        self._username, self._password = username, password
        self.owner, self.on_event, self.on_state, self.resync = owner, on_event, on_state, resync
        self.state = LinkState.CONNECTING
        self._stop = threading.Event()
        self._tries = 0  # connections tried
        self._was_up = False  # it was up once
        self._client: ServerPort | None = None
        self._thread: threading.Thread | None = None

    def __repr__(self) -> str:
        return f"ServerLink(session={self.session_id}, port={self.port}, {self.state})"

    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, name=f"link-{self.session_id[:12]}", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """Ends the link: its stream closed (which ends a read waiting on it), its thread waited for a moment."""
        self._stop.set()
        if (client := self._client) is not None:
            client.close()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(CLOSE_SECONDS)

    def call(self, action: Callable[[ServerPort], T]) -> T:
        """Blocking. `action` on a client of its own, made only after the port is checked to be the pane's own
        listener again, as before every connect; NotSent (nothing was sent) when the link is not up or the check
        fails."""
        if self.state != LinkState.UP:
            raise NotSent(NOT_LINKED)
        if not self.owner(self.port):
            logger.warning("session %s: port %d is not its pane's listener: nothing sent", self.session_id, self.port)
            raise NotSent(NOT_LINKED)
        client = self.protocol.client(self.port, self._username, self._password)
        try:
            return action(client)
        finally:
            client.close()

    def _set(self, state: LinkState) -> None:
        if state != self.state:
            self.state = state
            self.on_state(state)

    def run(self) -> None:
        """Blocking (the link's thread): until closed, or refused for good."""
        attempt = 0
        while not self._stop.is_set():
            if not self.owner(self.port):
                logger.warning("session %s: port %d is not its pane's listener: not linked", self.session_id, self.port)
                break
            if self._connect():
                attempt = 0  # it was up: the next drop starts the backoff again
            if self._stop.is_set():
                break
            self._set(LinkState.DOWN)
            delay = BACKOFF[min(attempt, len(BACKOFF) - 1)]
            attempt += 1
            if self._stop.wait(delay):
                break
        self._set(LinkState.CLOSED)

    def _connect(self) -> bool:
        """One connection, until it drops; whether it was up."""
        client = self._client = self.protocol.client(self.port, self._username, self._password)
        self._tries += 1
        up = False
        try:
            client.request("GET", HEALTH)
            with client.events() as events:
                self.resync(client)
                up = self._was_up = True
                self._set(LinkState.UP)
                for event in events:
                    if self._stop.is_set():
                        break
                    self.on_event(event)
            if not self._stop.is_set():
                logger.info("session %s: the server on port %d closed its event stream", self.session_id, self.port)
        except Resync:
            logger.info("session %s: the server on port %d was reset; linking again", self.session_id, self.port)
        except (Unavailable, Conflict, NotFound) as exc:  # fixed texts (`client.py`): nothing secret in them
            if not self._stop.is_set():
                # Its agent still starting (it listens before it answers): not news, for its first few tries.
                starting = not self._was_up and self._tries <= STARTING_TRIES
                level = logging.DEBUG if starting else logging.INFO
                logger.log(level, "session %s: link to port %d down: %s", self.session_id, self.port, exc)
        except Exception as exc:  # noqa: BLE001 - one bad event must not end the link: logged, connected again
            logger.warning("session %s: link to port %d failed (%s)", self.session_id, self.port, type(exc).__name__)
        finally:
            self._client = None
            client.close()
        return up
