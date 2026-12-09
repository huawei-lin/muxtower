"""/v1/stream: one WebSocket per client. The client subscribes to topics; the server pushes frames.

Auth, in order: the stream cookie (same-origin app only), `Sec-WebSocket-Protocol: muxtower,
bearer.<token>`, then `?access_token=` for proxies that pass nothing else. Deliberately not `?token=`:
gates in front (e.g. a password/token gate) treat an unknown `token` parameter as a guessing attempt."""

import asyncio
import logging
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from muxtower.auth.deps import WS_BEARER_PREFIX, WS_SUBPROTOCOL, CurrentDevice
from muxtower.auth.stream_cookie import COOKIE_NAME, COOKIE_PATH, MAX_AGE_SECONDS
from muxtower.errors import Conflict, NotFound, Unavailable
from muxtower.infra.tmux import TmuxError
from muxtower.listen.service import SpokenFrame
from muxtower.sessions.models import ConversationItem, Session
from muxtower.terminal.patches import ScreenUpdate

logger = logging.getLogger("muxtower.stream")
FULL_EVERY = 200  # patches in a row before a whole screen again, to set right whatever went wrong
QUERY_TOKEN = "access_token"  # noqa: S105 - a parameter name, not a secret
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


class StreamPing(BaseModel):
    """Is this connection still alive? Answered with a `pong` frame (a daemon older than this answers with an
    `error` frame: any frame says the connection works)."""

    type: Literal["ping"]


ClientMessage = Annotated[StreamSubscribe | StreamPing, Field(discriminator="type")]
CLIENT_MESSAGE: TypeAdapter[StreamSubscribe | StreamPing] = TypeAdapter(ClientMessage)


class SessionsFrame(BaseModel):
    type: Literal["sessions"] = "sessions"
    sessions: list[Session]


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


class ErrorFrame(BaseModel):
    type: Literal["error"] = "error"
    message: str


class PongFrame(BaseModel):
    type: Literal["pong"] = "pong"


ServerFrame = Annotated[
    SessionsFrame | ScreenFrame | ScreenPatchFrame | ConversationFrame | ErrorFrame | PongFrame | SpokenFrame,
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


def _authenticate(ws: WebSocket) -> tuple[str | None, bool]:
    """Blocking (the database). (device name or None, whether the client offered the muxtower subprotocol)."""
    state = ws.app.state
    offered = [p.strip() for p in ws.headers.get("sec-websocket-protocol", "").split(",") if p.strip()]
    origin, host = ws.headers.get("origin"), ws.headers.get("host")

    cookie = ws.cookies.get(COOKIE_NAME)
    if cookie and state.origins.same_origin(origin, host):
        name = state.stream_cookies.verify(cookie)
        if name is not None and (name in state.tokens.extra or any(t.name == name for t in state.tokens.list())):
            return name, WS_SUBPROTOCOL in offered

    token = next((p.removeprefix(WS_BEARER_PREFIX) for p in offered if p.startswith(WS_BEARER_PREFIX)), None)
    token = token or ws.query_params.get(QUERY_TOKEN, "")
    device = state.tokens.verify(token)
    return (device.name if device else None), WS_SUBPROTOCOL in offered


class _Connection:
    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self.app = ws.app
        self.queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        self.screens: dict[str, int] = {}  # session id -> history
        self.patched: dict[str, int | None] = {}  # session id -> the screen it last got, when it takes patches
        self.patches_since_full: dict[str, int] = {}
        self.listening: set[str] = set()  # sessions whose spoken summaries it takes (Live's Read aloud)

    async def send(self, frame: BaseModel) -> None:
        await self.ws.send_text(frame.model_dump_json())

    async def send_sessions(self) -> None:
        sessions = await asyncio.to_thread(self.app.state.directory.list)
        await self.send(SessionsFrame(sessions=sessions))

    async def handle(self, message: StreamSubscribe) -> None:
        bus, directory = self.app.state.bus, self.app.state.directory
        if message.topic == "sessions":
            if message.type == "subscribe":
                bus.subscribe("sessions", self.queue)
                await self.send_sessions()
            else:
                bus.unsubscribe("sessions", self.queue)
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
            await self.send(ErrorFrame(message=str(exc) or "cannot open screen"))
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
        bus = self.app.state.bus
        if kind == "unsubscribe":
            bus.unsubscribe(f"conversation:{session_id}", self.queue)
            return
        # Subscribed even when it cannot be read now: just after a restart (the app connects again at once,
        # sending what it was subscribed to) the session may not be known yet, or its node not linked again;
        # its items are carried here as soon as they come (the app reads what it missed over HTTP).
        bus.subscribe(f"conversation:{session_id}", self.queue)
        try:
            latest = await asyncio.to_thread(self.app.state.directory.conversation, session_id, 0, 100)
        except (NotFound, Conflict, Unavailable) as exc:
            await self.send(ErrorFrame(message=str(exc)))
            return
        await self.send(ConversationFrame(session_id=session_id, items=latest.items))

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
            topic, payload = await self.queue.get()
            if topic == "sessions":
                await self.send_sessions()
            elif topic.startswith("screen:"):
                await self.send(self.screen_frame(topic.split(":", 1)[1], payload))
            elif topic.startswith("conversation:"):
                await self.send(ConversationFrame(session_id=topic.split(":", 1)[1], items=payload))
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
        self.app.state.bus.unsubscribe_all(self.queue)
        listen = getattr(self.app.state, "listen", None)
        if listen is not None:
            for session_id in self.listening:
                listen.unlisten(session_id)  # the phone went away: so does its target
        for session_id, history in self.screens.items():
            self.app.state.directory.watch_screen(session_id, history, False)


@router.websocket("/stream")
async def stream(ws: WebSocket) -> None:
    device, wants_subprotocol = await asyncio.to_thread(_authenticate, ws)
    if not ws.app.state.origins.websocket_allowed(ws.headers.get("origin"), ws.headers.get("host")):
        await ws.close(code=4403)
        return
    if device is None:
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
