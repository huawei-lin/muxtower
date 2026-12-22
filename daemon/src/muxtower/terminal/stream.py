"""/v1/stream: one WebSocket per client. The client subscribes to topics; the server pushes frames.

Auth, in order: the stream cookie (same-origin app only), `Sec-WebSocket-Protocol: muxtower,
bearer.<token>`, then `?access_token=` for proxies that pass nothing else. Deliberately not `?token=`:
gates in front (e.g. a password/token gate) treat an unknown `token` parameter as a guessing attempt."""

import asyncio
import contextlib
import itertools
import logging
import time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from muxtower.auth.deps import WS_SUBPROTOCOL, CurrentDevice, verified
from muxtower.auth.presented import offered_protocols, socket_token
from muxtower.auth.stream_cookie import COOKIE_NAME, COOKIE_PATH, MAX_AGE_SECONDS
from muxtower.errors import Conflict, NotFound, Unavailable
from muxtower.infra.tmux import TmuxError
from muxtower.listen.service import SpokenFrame
from muxtower.security.middleware import mark
from muxtower.security.models import FailureKind, Mark, NotAGuess
from muxtower.sessions.models import ConversationItem, ConversationNews, Session
from muxtower.terminal.patches import ScreenUpdate
from muxtower.terminal.session_frames import SessionFrames, Snapshot

logger = logging.getLogger("muxtower.stream")
FULL_EVERY = 200  # patches in a row before a whole screen again, to set right whatever went wrong
LATEST = 100  # the items a conversation subscription starts with
# A conversation that cannot be read yet (just after a restart: the session not known, its node not linked
# again) is tried again whenever the session list changes, and at the latest after each of these waits.
RETRY_SECONDS = (1.0, 2.0, 4.0, 8.0, 15.0)
# Never read again sooner than this after the last read: a busy hub publishes its session list most ticks,
# and a node's conversation that is unavailable is asked of the node each time.
RETRY_FLOOR_SECONDS = 1.0
# A session list equal to the last one sent is sent again only this long after it: the app also fills its list from the
# answers to its own requests, and one read between two changes would else stay shown when the second undid the first.
OWED_SECONDS = 10.0
router = APIRouter(prefix="/v1", tags=["stream"])


class StreamSubscribe(BaseModel):
    type: Literal["subscribe", "unsubscribe"]
    topic: Literal["sessions", "screen", "conversation", "spoken"]
    session_id: str | None = None
    history: int = Field(default=200, ge=0, le=5000)
    encoding: Literal["full", "lines"] = Field(
        default="full",
        description='screen: "lines" sends a full screen (with its `seq`), then `screen_patch` frames; a client '
        "of its own may ignore it",
    )
    changes: bool = Field(
        default=False,
        description="sessions: the whole list once (with its `seq`), then `sessions_changes` frames; an older daemon "
        "ignores it and sends whole lists",
    )


class StreamPing(BaseModel):
    """Is this connection still alive? Answered with a `pong` frame (a daemon older than this answers with an
    `error` frame: any frame says the connection works)."""

    type: Literal["ping"]


ClientMessage = Annotated[StreamSubscribe | StreamPing, Field(discriminator="type")]
CLIENT_MESSAGE: TypeAdapter[StreamSubscribe | StreamPing] = TypeAdapter(ClientMessage)


class SessionsFrame(BaseModel):
    type: Literal["sessions"] = "sessions"
    sessions: list[Session]
    seq: int | None = Field(
        default=None, description="with `changes`: the number the next changes build on; else left out of the frame"
    )


class SessionsChangesFrame(BaseModel):
    """What makes the next session list of the one numbered `base`, the last this client was sent: `removed` left out,
    each of `changed` in its place, or after the others when new, then all arranged as in `order` where that is given.
    That is the list numbered `seq`; numbers name lists, they do not order them. Nothing in it: the list is as it was.
    A client whose last list is not `base` subscribes again for a whole one."""

    type: Literal["sessions_changes"] = "sessions_changes"
    base: int
    seq: int
    changed: list[Session] = Field(description="whole, new or different")
    removed: list[str] = Field(description="ids")
    order: list[str] | None = Field(description="every id, where the order is not what the rest gives")


class ScreenFrame(BaseModel):
    type: Literal["screen"] = "screen"
    session_id: str
    ansi: str
    seq: int | None = Field(default=None, description='with encoding "lines": the number the next patch builds on')


class ScreenPatchFrame(BaseModel):
    """The next screen as ops on the screen numbered `base` (`terminal/patches.py`): `[start, count]` copies
    those lines of it, a string is a new line; joined with newlines, the screen numbered `seq`. A client
    whose last screen is not `base` subscribes again for a full one."""

    type: Literal["screen_patch"] = "screen_patch"
    session_id: str
    base: int
    seq: int
    ops: list[list[int] | str]


class ConversationFrame(BaseModel):
    """New or changed conversation items (merge by `seq`)."""

    type: Literal["conversation"] = "conversation"
    session_id: str
    items: list[ConversationItem]
    thread: str | None = Field(
        default=None,
        description="the conversation the items are of (`Conversation.thread`): another one than shown is read again, "
        "in place of all shown",
    )


class ErrorFrame(BaseModel):
    type: Literal["error"] = "error"
    message: str
    topic: str | None = Field(
        default=None,
        description="the topic a subscription to which failed; with a conversation's, the daemon keeps trying "
        "and sends its items once it can read it",
    )
    session_id: str | None = Field(default=None, description="the session of that subscription")


class PongFrame(BaseModel):
    type: Literal["pong"] = "pong"


ServerFrame = Annotated[
    SessionsFrame
    | SessionsChangesFrame
    | ScreenFrame
    | ScreenPatchFrame
    | ConversationFrame
    | ErrorFrame
    | PongFrame
    | SpokenFrame,
    Field(discriminator="type"),
]


class StreamSchema(BaseModel):
    """Documents the WebSocket message shapes so they reach the generated client types."""

    client: ClientMessage
    server: ServerFrame
    conversation: ConversationFrame | None = None
    spoken: SpokenFrame | None = None


@router.get("/stream/schema")
def stream_schema() -> StreamSchema:
    return StreamSchema(client=StreamSubscribe(type="subscribe", topic="sessions"), server=ErrorFrame(message=""))


@router.post("/stream/cookie", status_code=204)
def stream_cookie(request: Request, device: CurrentDevice) -> Response:
    """Sets an HttpOnly cookie that authenticates /v1/stream for a same-origin page."""
    value = request.app.state.stream_cookies.issue(device.name)
    secure = request.url.scheme == "https" or (request.app.state.settings.public_url or "").startswith("https")
    response = Response(status_code=204)
    response.set_cookie(
        COOKIE_NAME, value, max_age=MAX_AGE_SECONDS, path=COOKIE_PATH, httponly=True, secure=secure,
        samesite="strict",
    )  # fmt: skip
    return response


def _refusal(ws: WebSocket) -> Mark:
    """What a refused socket presented: nothing, only a cookie this daemon made (expired, or its device revoked:
    the owner's), or a token that is wrong."""
    if socket_token(ws).strip():
        return FailureKind.DEVICE_TOKEN
    cookie = ws.cookies.get(COOKIE_NAME)
    if cookie and not ws.app.state.stream_cookies.ours(cookie):
        return FailureKind.DEVICE_TOKEN
    return NotAGuess.STALE_OURS if cookie else NotAGuess.NO_CREDENTIAL


def _authenticate(ws: WebSocket) -> tuple[str | None, bool]:
    """Blocking (the database). (device name or None, whether the client offered the muxtower subprotocol)."""
    state = ws.app.state
    offered = offered_protocols(ws)
    origin, host = ws.headers.get("origin"), ws.headers.get("host")

    cookie = ws.cookies.get(COOKIE_NAME)
    if cookie and state.origins.same_origin(origin, host):
        name = state.stream_cookies.verify(cookie)
        if name is not None and (name in state.tokens.extra or any(t.name == name for t in state.tokens.list())):
            return name, WS_SUBPROTOCOL in offered

    device = verified(ws, state.tokens, socket_token(ws))
    return (device.name if device else None), WS_SUBPROTOCOL in offered


class _Connection:
    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self.app = ws.app
        self.queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        # Reading a list, sending it and noting it as sent are one step: the reader (a subscribe) and the writer both do
        # it, and one crossing the other would leave the client the older list.
        self.sending_sessions = asyncio.Lock()
        self.lists_sessions = False  # subscribed to the session list
        self.takes_changes = False  # and takes what changed in it
        self.sent_sessions: tuple[Snapshot, float] | None = None  # the last session list this client was sent, and when
        self.owes_sessions = False  # one equal to it was not sent since
        self.screens: dict[str, int] = {}  # session id -> history
        self.patched: dict[str, int | None] = {}  # session id -> the screen it last got, when it takes patches
        self.patches_since_full: dict[str, int] = {}
        self.listening: set[str] = set()  # sessions whose spoken summaries it takes (Live's Read aloud)
        # Conversations subscribed to, not readable yet: the task trying again, and its queue of list changes.
        self.pending: dict[str, tuple[asyncio.Task[None], asyncio.Queue[tuple[str, Any]]]] = {}

    async def send(self, frame: BaseModel) -> None:
        await self.ws.send_text(frame.model_dump_json())

    async def send_sessions(self, always: bool = False, whole: bool = False) -> None:
        """The session list as it is now, unless it is, to the byte, what this client was sent last (`always`: also
        then, for a subscribe and one owed). To a client that takes changes, what differs from that last one."""
        frames: SessionFrames = self.app.state.session_frames
        async with self.sending_sessions:
            if not self.lists_sessions:
                return
            last, numbered = self.sent_sessions, self.takes_changes

            def make() -> tuple[Snapshot, str | None]:
                now = frames.snapshot(self.app.state.directory.list())
                if not always and last and time.monotonic() - last[1] < OWED_SECONDS and last[0].same(now):
                    return now, None
                if numbered and last and not whole:
                    return now, frames.changes(last[0], now)
                return now, frames.whole(now, numbered)

            snapshot, text = await asyncio.to_thread(make)
            if text is None:
                self.owes_sessions = True  # what it was sent last stays what the next changes build on
                return
            await self.ws.send_text(text)
            self.sent_sessions, self.owes_sessions = (snapshot, time.monotonic()), False

    async def list_sessions(self, wanted: bool, changes: bool = False) -> None:
        """Subscribed to the session list, or no longer. Nothing sent before counts from here on."""
        async with self.sending_sessions:
            self.lists_sessions, self.takes_changes = wanted, wanted and changes
            self.sent_sessions, self.owes_sessions = None, False

    async def next(self) -> tuple[str, Any] | None:
        """What was published next; None: a session list not sent (`owes_sessions`) is due now."""
        if not self.owes_sessions or self.sent_sessions is None:
            return await self.queue.get()
        try:
            due = self.sent_sessions[1] + OWED_SECONDS - time.monotonic()
            return await asyncio.wait_for(self.queue.get(), max(due, 0.0))
        except TimeoutError:
            return None

    async def handle(self, message: StreamSubscribe) -> None:
        bus, directory = self.app.state.bus, self.app.state.directory
        if message.topic == "sessions":
            if message.type == "subscribe":
                await self.list_sessions(True, message.changes)
                bus.subscribe("sessions", self.queue)
                await self.send_sessions(always=True, whole=True)
            else:
                bus.unsubscribe("sessions", self.queue)
                await self.list_sessions(False)
            return
        session_id = message.session_id or ""
        if message.topic == "spoken":
            await self.handle_spoken(message.type, session_id)
            return
        if message.topic == "conversation":
            await self.handle_conversation(message.type, session_id)
            return
        if message.type == "unsubscribe":
            if session_id in self.screens:
                bus.unsubscribe(f"screen:{session_id}", self.queue)
                directory.watch_screen(session_id, self.screens.pop(session_id), False)
                self.patched.pop(session_id, None)
            return
        try:
            screen = await asyncio.to_thread(self.app.state.directory.screen, session_id, message.history)
        except (
            NotFound,
            Conflict,
            TmuxError,
            Unavailable,
        ) as exc:  # unknown session, no screen, pane gone, tmux failure
            await self.send(ErrorFrame(message=str(exc) or "cannot open screen", topic="screen", session_id=session_id))
            return
        if session_id in self.screens:
            directory.watch_screen(session_id, self.screens[session_id], False)
        self.screens[session_id] = message.history
        if message.encoding == "lines":
            self.patched[session_id] = None  # the next screen comes whole, numbered; patches follow it
        else:
            self.patched.pop(session_id, None)
        directory.watch_screen(session_id, message.history, True)
        bus.subscribe(f"screen:{session_id}", self.queue)
        await self.send(ScreenFrame(session_id=session_id, ansi=screen.ansi or screen.text))

    async def handle_spoken(self, kind: str, session_id: str) -> None:
        """Listening to a session (or no longer): its spoken summaries come here; it is summarized meanwhile."""
        listen, bus = getattr(self.app.state, "listen", None), self.app.state.bus
        if listen is None or not session_id:
            return
        if kind == "subscribe" and session_id not in self.listening:
            self.listening.add(session_id)
            await asyncio.to_thread(listen.listen, session_id)  # looks the session up (the database, git)
            bus.subscribe(f"spoken:{session_id}", self.queue)
        elif kind == "unsubscribe" and session_id in self.listening:
            self.listening.discard(session_id)
            listen.unlisten(session_id)
            bus.unsubscribe(f"spoken:{session_id}", self.queue)

    async def handle_conversation(self, kind: str, session_id: str) -> None:
        """Subscribed even when it cannot be read now: just after a restart (the app connects again at once,
        sending what it was subscribed to) the session may not be known yet, or its node not linked again.
        Then it is tried again (`retry`) until it can be read: its latest items are sent, as on any subscribe,
        and that read starts following its transcript, so its items come from then on."""
        bus = self.app.state.bus
        self.cancel_pending(session_id)
        if kind == "unsubscribe":
            bus.unsubscribe(f"conversation:{session_id}", self.queue)
            return
        bus.subscribe(f"conversation:{session_id}", self.queue)
        try:
            await self.send_latest(session_id)
        except (NotFound, Unavailable) as exc:
            # Watching the session list from now: a change before the error frame is out counts too.
            changed: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
            bus.subscribe("sessions", changed)
            self.pending[session_id] = (asyncio.create_task(self.retry(session_id, changed)), changed)
            await self.send(ErrorFrame(message=str(exc), topic="conversation", session_id=session_id))
        except Conflict as exc:  # it has no conversation: nothing to wait for
            await self.send(ErrorFrame(message=str(exc), topic="conversation", session_id=session_id))

    async def send_latest(self, session_id: str) -> None:
        latest = await asyncio.to_thread(self.app.state.directory.conversation, session_id, 0, LATEST)
        await self.send(ConversationFrame(session_id=session_id, items=latest.items, thread=latest.thread))

    async def retry(self, session_id: str, changed: asyncio.Queue[tuple[str, Any]]) -> None:
        """A conversation subscribed to that could not be read: read again when the session list changes
        (the session found, its node linked again) or after the next of `RETRY_SECONDS` (the last repeats),
        never sooner than `RETRY_FLOOR_SECONDS` after the last read, until it can be; then its latest items are
        sent. Stops when unsubscribed or the connection closes."""
        bus, loop = self.app.state.bus, asyncio.get_running_loop()
        last = loop.time()  # the first read was just now
        try:
            for attempt in itertools.count():
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(changed.get(), RETRY_SECONDS[min(attempt, len(RETRY_SECONDS) - 1)])
                if (soon := RETRY_FLOOR_SECONDS - (loop.time() - last)) > 0:
                    await asyncio.sleep(soon)
                while not changed.empty():  # one read for a burst of changes
                    changed.get_nowait()
                last = loop.time()
                try:
                    await self.send_latest(session_id)
                except (NotFound, Unavailable):
                    continue
                except Conflict:
                    return
                except Exception:  # never silently: it is tried again
                    logger.exception("reading a conversation subscribed to failed")
                    continue
                return
        finally:
            bus.unsubscribe("sessions", changed)
            if self.pending.get(session_id, (None,))[0] is asyncio.current_task():
                del self.pending[session_id]

    def cancel_pending(self, session_id: str) -> None:
        pending = self.pending.pop(session_id, None)
        if pending is not None:
            task, changed = pending
            task.cancel()
            self.app.state.bus.unsubscribe("sessions", changed)  # also when it never ran

    async def reader(self) -> None:
        while True:
            raw = await self.ws.receive_text()
            try:
                message = CLIENT_MESSAGE.validate_json(raw)
            except ValidationError as exc:
                await self.send(ErrorFrame(message=f"bad message: {exc.errors()[0]['msg']}"))
                continue
            if isinstance(message, StreamPing):
                await self.send(PongFrame())
                continue
            try:
                await self.handle(message)
            except ValidationError as exc:
                await self.send(ErrorFrame(message=f"bad message: {exc.errors()[0]['msg']}"))

    async def writer(self) -> None:
        while True:
            published = await self.next()
            if published is None:
                await self.send_sessions(always=True)
                continue
            topic, payload = published
            if topic == "sessions":
                await self.send_sessions()
            elif topic.startswith("screen:"):
                await self.send(self.screen_frame(topic.split(":", 1)[1], payload))
            elif topic.startswith("conversation:"):
                news: ConversationNews = payload
                frame = ConversationFrame(session_id=topic.split(":", 1)[1], items=news.items, thread=news.thread)
                await self.send(frame)
            elif topic.startswith("spoken:"):
                await self.send(payload)

    def screen_frame(self, session_id: str, update: ScreenUpdate) -> BaseModel:
        """A patch where this connection takes them and has the screen it builds on; else the whole screen."""
        if session_id not in self.patched:
            return ScreenFrame(session_id=session_id, ansi=update.ansi)
        sent = self.patches_since_full.get(session_id, 0)
        if (
            update.ops is not None
            and update.base is not None
            and self.patched[session_id] == update.base
            and sent < FULL_EVERY
        ):
            self.patched[session_id] = update.seq
            self.patches_since_full[session_id] = sent + 1
            return ScreenPatchFrame(session_id=session_id, base=update.base, seq=update.seq, ops=update.ops)
        self.patched[session_id] = update.seq
        self.patches_since_full[session_id] = 0
        return ScreenFrame(session_id=session_id, ansi=update.ansi, seq=update.seq)

    def close(self) -> None:
        for session_id in list(self.pending):
            self.cancel_pending(session_id)
        self.app.state.bus.unsubscribe_all(self.queue)
        self.lists_sessions, self.sent_sessions = False, None
        listen = getattr(self.app.state, "listen", None)
        if listen is not None:
            for session_id in self.listening:
                listen.unlisten(session_id)  # the phone went away: so does its target
        for session_id, history in self.screens.items():
            self.app.state.directory.watch_screen(session_id, history, False)


@router.websocket("/stream")
async def stream(ws: WebSocket) -> None:
    # First, before any credential is looked at: a page the owner visits can open sockets here from their address,
    # and what it presents must count for nothing.
    if not ws.app.state.origins.websocket_allowed(ws.headers.get("origin"), ws.headers.get("host")):
        mark(ws.scope, NotAGuess.ORIGIN)  # configuration, not a credential
        await ws.close(code=4403)
        return
    device, wants_subprotocol = await asyncio.to_thread(_authenticate, ws)
    if device is None:
        mark(ws.scope, _refusal(ws))
        await ws.close(code=4401)
        return
    await ws.accept(subprotocol=WS_SUBPROTOCOL if wants_subprotocol else None)
    conn = _Connection(ws)
    tasks = [asyncio.create_task(conn.reader()), asyncio.create_task(conn.writer())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if task.cancelled():
                continue
            exc = task.exception()
            if exc and not isinstance(exc, WebSocketDisconnect | RuntimeError):
                logger.error("stream for %s failed", device, exc_info=exc)
    finally:
        # No awaiting here: this also runs when the handler itself is being cancelled.
        for task in tasks:
            task.cancel()
        conn.close()
