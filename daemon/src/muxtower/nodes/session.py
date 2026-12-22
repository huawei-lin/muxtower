"""One open link from this node to its hub: what the node tells the hub, and the hub's requests."""

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from websockets.asyncio.client import ClientConnection
from websockets.exceptions import ConnectionClosed

from muxtower.errors import Invalid, Unavailable
from muxtower.infra.bus import EventBus
from muxtower.nodes import protocol
from muxtower.nodes.api import CHANGES_LIST, NodeApi
from muxtower.nodes.link import NodeLink, parse
from muxtower.sessions.models import ConversationNews
from muxtower.sessions.monitor import Monitor

logger = logging.getLogger("muxtower.hub")

RESEND_SECONDS = 60.0
PROCESS_SECONDS = 5.0
PLANS_SECONDS = 2.0  # how often it looks whether its plans were read again (memory only)
USAGE_SECONDS = 10.0  # how often its Claude Code processes are looked at (files, no network)
DEBOUNCE_SECONDS = 0.3


class LinkSession:
    """One open link: what this node tells the hub, and the hub's requests."""

    def __init__(
        self, ws: ClientConnection, api: NodeApi, monitor: Monitor, bus: EventBus, hello: Callable[[], protocol.Hello],
        told: Callable[[str, Any], None] = lambda kind, data: None,
    ) -> None:  # fmt: skip
        self.ws = ws
        self.api = api
        self.monitor = monitor
        self.bus = bus
        self.hello = hello
        self.told = told  # the hub's events
        self.queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        self.asks = NodeLink("the hub", ws.send, lambda code: ws.close(code=code))  # this node's requests
        self.dirty = asyncio.Event()
        self.screens: dict[str, list[int]] = {}

    async def run(self) -> None:
        bus = self.bus
        hello = await asyncio.to_thread(self.hello)
        await self.ws.send(protocol.event("hello", hello.model_dump(mode="json")))
        bus.subscribe("sessions", self.queue)
        bus.subscribe("conversation:*", self.queue)
        bus.subscribe("fresh_start_failed:*", self.queue)
        self.dirty.set()
        loops = (
            self.read(), self.pump(), self.report(), self.processes(), self.usage(), self.plans(), self.security(),
        )  # fmt: skip
        tasks = [asyncio.create_task(t) for t in loops]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()  # a closed link raises ConnectionClosed here
        finally:
            for task in tasks:
                task.cancel()
            self.asks.close()  # what waits on the hub fails now
            bus.unsubscribe_all(self.queue)
            for session_id, histories in self.screens.items():
                for history in histories:
                    self.monitor.remove_viewer(session_id, history)

    async def report(self) -> None:
        """The sessions here, whole: soon after a change, and every minute regardless."""
        sent_accounts = None
        sent_runtimes = None
        while True:
            try:
                await asyncio.wait_for(self.dirty.wait(), RESEND_SECONDS)
            except TimeoutError:
                pass
            self.dirty.clear()
            sessions = await asyncio.to_thread(self.api.sessions)
            await self.ws.send(protocol.event("sessions", sessions))
            accounts = await asyncio.to_thread(self.api.directory.local.account_infos)
            if accounts != sent_accounts:
                await self.ws.send(protocol.event("accounts", [item.model_dump() for item in accounts]))
                sent_accounts = accounts
            runtimes = await asyncio.to_thread(self.api.launcher.runtimes)
            if runtimes != sent_runtimes:
                await self.ws.send(protocol.event("runtimes", [item.model_dump(mode="json") for item in runtimes]))
                sent_runtimes = runtimes
            await asyncio.sleep(DEBOUNCE_SECONDS)

    async def processes(self) -> None:
        """Which Remote Control sessions run here: when that changes (the first time on every link)."""
        sent: list[dict[str, Any]] | None = None
        while True:
            running = await asyncio.to_thread(self.api.running)
            if running != sent:
                await self.ws.send(protocol.event("running", running))
                sent = running
            await asyncio.sleep(PROCESS_SECONDS)

    async def usage(self) -> None:
        """What this daemon uses (`usage/`), as last sampled: the hub shows it with the other machines."""
        while True:
            if (usage := self.api.usage()) is not None:
                await self.ws.send(protocol.event("usage", usage.model_dump(mode="json")))
            await asyncio.sleep(USAGE_SECONDS)

    async def plans(self) -> None:
        """The plans this machine read (`subscriptions/`), whole: on every link, then each time they change."""
        reader, sent = self.api.plans, None
        if reader is None:
            await asyncio.Event().wait()  # none here: nothing to send, ever
            return
        while True:
            if reader.version != sent:
                sent = reader.version
                reports = reader.told().model_dump(mode="json")
                await self.ws.send(protocol.event("plan_usage", reports))
            await asyncio.sleep(PLANS_SECONDS)

    async def security(self) -> None:
        """This daemon's security incidents (`security/`): its open one and the one that ended last, whole, on
        every link and each time they are written. The hub tells the owner; an older hub ignores the event."""
        incidents, sent = self.api.incidents, None
        if incidents is None:
            await asyncio.Event().wait()
            return
        while True:
            if incidents.version != sent:
                sent = incidents.version
                told = [s.model_dump(mode="json") for s in incidents.told()]
                await self.ws.send(protocol.event("security", told))
            await asyncio.sleep(PLANS_SECONDS)

    async def pump(self) -> None:
        while True:
            topic, payload = await self.queue.get()
            if topic == "sessions":
                self.dirty.set()
            elif topic.startswith("conversation:"):
                news: ConversationNews = payload
                items = [i.model_dump(mode="json") for i in news.items]
                told = {"session_id": topic.split(":", 1)[1], "items": items, "thread": news.thread}
                await self.ws.send(protocol.event("conversation", told))  # an older hub reads no `thread`
            elif topic.startswith("fresh_start_failed:"):  # the hub tells the owner (an older hub: nobody)
                told = {"session_id": topic.split(":", 1)[1], "why": str(payload or "")}
                await self.ws.send(protocol.event("fresh_start_failed", told))
            elif topic.startswith("screen:"):
                ansi = payload.ansi  # a ScreenUpdate: the hub works out its own patches (`terminal/patches.py`)
                await self.ws.send(protocol.event("screen", {"session_id": topic.split(":", 1)[1], "ansi": ansi}))

    async def read(self) -> None:
        async for raw in self.ws:
            frame = parse(raw if isinstance(raw, str) else raw.decode())
            if frame is not None and isinstance(frame.get("method"), str) and "id" in frame:
                asyncio.create_task(self.answer(frame))
            elif frame is not None and "id" in frame:  # the hub answers this node's request
                self.asks.answered(frame)
            elif frame is not None and isinstance(frame.get("event"), str):
                self.told(frame["event"], frame.get("data"))

    async def answer(self, frame: dict[str, Any]) -> None:
        method, params = frame["method"], frame.get("params") or {}
        try:
            if method not in protocol.METHODS:
                raise Invalid(f"unknown method {method}")
            result: Any = None
            if method in ("watch_screen", "unwatch_screen"):
                self.watch(str(params.get("session_id")), int(params.get("history", 200)), method == "watch_screen")
            else:
                result = await asyncio.to_thread(self.api.handle, method, params)
                if method in CHANGES_LIST:
                    self.bus.publish("sessions", None)  # for this node's own clients and the hub
            reply = protocol.answer(frame["id"], result)
        except Exception as exc:  # noqa: BLE001 - every failure goes back to the hub as its status
            if protocol.status_of(exc) == 502 and not isinstance(exc, Unavailable):
                logger.exception("the hub's %s failed here", method)
            reply = protocol.failure(frame["id"], exc)
        try:
            await self.ws.send(reply)
        except ConnectionClosed:
            pass

    def watch(self, session_id: str, history: int, watching: bool) -> None:
        histories = self.screens.setdefault(session_id, [])
        if watching:
            histories.append(history)
            self.monitor.add_viewer(session_id, history)
            self.bus.subscribe(f"screen:{session_id}", self.queue)
        elif history in histories:
            histories.remove(history)
            self.monitor.remove_viewer(session_id, history)
        if not histories:
            self.screens.pop(session_id, None)
            self.bus.unsubscribe(f"screen:{session_id}", self.queue)
