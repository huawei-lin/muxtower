"""This daemon as a node of a hub: joining it once, then keeping one link open to it, whatever restarts.

The node always dials out (`wss://<hub>/v1/nodes/link`), so it needs no address of its own that the
hub or a phone could reach: a laptop behind any network works. Extra headers from the config go with
every request to the hub, for a gate in front of it. The link says hello, reports the sessions here
whole on every change (and every minute, should a change have been missed), forwards conversation items
as the stream here has them and the screens the hub watches, and answers the hub's requests
(`NodeApi`). When it drops, it is opened again, backing off up to half a minute; a hub that no longer
knows this node closes it with CLOSE_REVOKED, and the node forgets the hub."""

import asyncio
import logging
import random
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

import httpx
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException
from websockets.typing import Subprotocol

from muxtower.errors import Conflict, Invalid, NotSent, Unavailable
from muxtower.infra.bus import EventBus
from muxtower.mcp.caller import CALLER
from muxtower.nodes import protocol
from muxtower.nodes.api import NodeApi
from muxtower.nodes.models import HubStatus, NodeClaimResult
from muxtower.nodes.session import LinkSession
from muxtower.nodes.store import HubStore, Joined
from muxtower.nodes.update import Updater
from muxtower.sessions.monitor import Monitor

logger = logging.getLogger("muxtower.hub")

MAX_BACKOFF_SECONDS = 30.0
STABLE_LINK_SECONDS = 5.0  # a link open this long resets backoff even when it drops with an error
ASK_SECONDS = 20.0
START_ASK_SECONDS = 60.0  # start_session: the hub may start it on another node, which may take 45 s there
# Just started, a node waits this long for its link before answering a team tool without the hub, which would
# say this machine is all there is. Only for the first STARTING_SECONDS: later a link down is told at once.
LINK_WAIT_SECONDS = 5.0
STARTING_SECONDS = 20.0
# Keepalive: the hub must answer a ping within PONG_SECONDS, or the link is taken for dead and made again. The
# hub answers from its event loop, which nothing slow may block (`infra/watchdog.py` logs what does).
PING_SECONDS = 20.0
PONG_SECONDS = 20.0


def link_url(hub: str) -> str:
    return "ws" + hub.rstrip("/").removeprefix("http") + "/v1/nodes/link"


class HubClient:
    def __init__(
        self, store: HubStore, headers: dict[str, str], api: NodeApi, monitor: Monitor, bus: EventBus,
        hello: Callable[[], protocol.Hello], updater: Updater | None = None,
    ) -> None:  # fmt: skip
        self.store = store
        self.headers = headers
        self.api = api
        self.monitor = monitor
        self.bus = bus
        self.hello = hello
        self.hub_accounts = False
        self.updater = updater or Updater("never")
        self._following: asyncio.Task[None] | None = None  # installing the hub's version, `_follow`
        self.connected = False
        self.error: str | None = None
        self._wake: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ws: ClientConnection | None = None
        self._session: LinkSession | None = None
        self.hub_protocol: int | None = None  # the link protocol the hub speaks, from its `hub` event
        # Whether this machine reads its plans (`subscriptions/`), as the hub last said; None: it never said (an
        # older hub), so none are read. Kept over a dropped link: the next one says it again.
        self.plan_usage: bool | None = None
        self.plan_usage_told: list[Callable[[], None]] = []
        self.started = time.monotonic()
        self._connected_at: float | None = None
        self.down_since: datetime | None = datetime.now().astimezone()  # since when it has had no link

    # --- joining (blocking, from a request thread) --------------------------------------------

    def status(self) -> HubStatus:
        joined = self.store.load()
        if joined is None:
            return HubStatus()
        return HubStatus(
            url=joined.url, name=joined.name, connected=self.connected, error=self.error,
            hub_version=self.updater.hub, update=self.updater.available,
        )  # fmt: skip

    def join(self, url: str, code: str) -> HubStatus:
        """Redeems a pairing code made on the hub for this node's own token, then links."""
        url = url.rstrip("/")
        try:
            response = httpx.post(
                f"{url}/v1/nodes/claim",
                json={"code": code, "name": self.hello().name},
                headers=self.headers,
                timeout=8,  # within the 10 s the CLI waits
            )
        except httpx.HTTPError as exc:
            raise Unavailable(f"cannot reach the hub: {exc}") from exc
        if response.status_code in (401, 404, 429):
            detail = response.json().get("detail", "") if "json" in response.headers.get("content-type", "") else ""
            raise Invalid(detail or f"the hub refused the code ({response.status_code})")
        if response.status_code != 200:
            raise Unavailable(f"the hub answered {response.status_code}; is a gate in front of it ([hub] headers)?")
        try:
            claimed = NodeClaimResult.model_validate(response.json())
        except ValueError as exc:  # pydantic's ValidationError is one too
            raise Unavailable("the hub's answer was not a node token; is a gate in front of it?") from exc
        self.store.save(Joined(url=url, name=claimed.name, token=claimed.token))
        self.error = None
        self._poke()
        return self.status()

    def leave(self) -> None:
        if self.store.load() is None:
            raise Conflict("this daemon has not joined a hub")
        self.store.clear()
        self.plan_usage = None  # its own setting again
        for told in self.plan_usage_told:
            told()
        self._poke()

    def _poke(self) -> None:
        """Wakes the loop: to link now, or to drop a link it should no longer have."""
        if self._loop is None:
            return
        self._loop.call_soon_threadsafe(self._wake_now)

    def _wake_now(self) -> None:
        if self._wake is not None:
            self._wake.set()
        if self._ws is not None and self.store.load() is None:
            asyncio.ensure_future(self._ws.close())

    # --- the link (event loop) ----------------------------------------------------------------

    async def run_loop(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        backoff = 1.0
        last_logged_error: str | None = None
        while True:
            self._wake.clear()
            joined = self.store.load()
            if joined is None:
                self.connected = False
                backoff = 1.0
                last_logged_error = None
                await self._wake.wait()
                continue
            self._connected_at = None
            incompatible = False
            try:
                await self._link(joined)
                backoff = 1.0
            except ConnectionClosed as exc:
                if exc.rcvd is not None and exc.rcvd.code == protocol.CLOSE_REVOKED:
                    logger.warning("the hub %s no longer knows this node; join it again", joined.url)
                    self.error = "the hub removed this node: join it again"
                    self.store.clear()
                    backoff = 1.0
                    last_logged_error = None
                    continue
                if exc.rcvd is not None and exc.rcvd.code == protocol.CLOSE_INCOMPATIBLE:
                    incompatible = True
                    if target := self.updater.refused():
                        await asyncio.to_thread(self.updater.install, target)  # restarts when it worked
                    self.error = self.updater.advice()
                    logger.warning("the hub refused this node: %s", self.error)
                else:
                    self.error = f"link closed ({exc.rcvd.code if exc.rcvd else 'no close frame'})"
            except InvalidStatus as exc:
                self.error = f"the hub answered {exc.response.status_code}"
            except (OSError, TimeoutError, WebSocketException) as exc:
                self.error = f"cannot reach the hub: {exc}"
            except Exception as exc:
                logger.exception("hub link failed")
                self.error = str(exc)
            self.connected = False
            if self.store.load() is None:
                backoff = 1.0
                last_logged_error = None
                continue
            if (
                not incompatible
                and self._connected_at is not None
                and time.monotonic() - self._connected_at >= STABLE_LINK_SECONDS
            ):
                backoff = 1.0
            delay = backoff + random.uniform(0, backoff / 2)  # noqa: S311 - jitter, not security
            backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
            if not incompatible:
                if self._connected_at is not None:
                    logger.info(
                        "lost link to %s (%s); reconnecting in %.1fs", joined.url, self.error or "closed", delay
                    )
                    last_logged_error = self.error
                elif self.error != last_logged_error:
                    logger.info("hub link to %s failed (%s); retrying in %.1fs", joined.url, self.error, delay)
                    last_logged_error = self.error
            try:
                await asyncio.wait_for(self._wake.wait(), delay)
            except TimeoutError:
                pass

    async def _link(self, joined: Joined) -> None:
        subprotocols = [Subprotocol("muxtower"), Subprotocol(f"bearer.{joined.token}")]
        async with connect(
            link_url(joined.url), additional_headers=self.headers, subprotocols=subprotocols,
            max_size=protocol.MAX_FRAME_BYTES, open_timeout=20, ping_interval=PING_SECONDS, ping_timeout=PONG_SECONDS,
        ) as ws:  # fmt: skip
            self._ws = ws
            self.connected, self.error, self.down_since = True, None, None
            self._connected_at = time.monotonic()
            logger.info("linked to the hub %s as %s", joined.url, joined.name)
            self.hub_accounts = False
            self._session = LinkSession(ws, self.api, self.monitor, self.bus, self.hello, self._told)
            try:
                await self._session.run()
            finally:
                self._ws, self._session = None, None
                self.connected, self.down_since = False, datetime.now().astimezone()

    def _told(self, kind: str, data: Any) -> None:
        """What the hub tells this node unasked: its version (`update.py`)."""
        if kind == "hub" and isinstance(data, dict):
            self.hub_accounts = data.get("accounts") is True
        if kind == "hub" and isinstance(data, dict) and isinstance(data.get("protocol"), int):
            self.hub_protocol = data["protocol"]
        if kind == "plan_usage" and isinstance(data, dict) and isinstance(data.get("enabled"), bool):
            if data["enabled"] != self.plan_usage:
                self.plan_usage = data["enabled"]
                for told in self.plan_usage_told:
                    told()
        following = self._following is not None and not self._following.done()
        if kind == "hub" and (target := self.updater.heard(data)) and not following:
            self._following = asyncio.create_task(self._follow(target))

    async def _follow(self, target: str | None) -> None:
        """Installs the hub's version (and restarts on it); after a failure, again later while it runs one."""
        while target:
            await asyncio.to_thread(self.updater.install, target)
            await asyncio.sleep(self.updater.retry_after(target))  # sooner while the index has not listed it yet
            target = self.updater.heard()

    # --- asking the hub (blocking, from a request thread) --------------------------------------

    def link_down(self) -> str:
        """What to tell an agent while this node has no link: that other machines are there, not shown."""
        joined = self.store.load()
        hub = f"the hub {joined.url}" if joined else "its hub"
        since = f" since {self.down_since:%H:%M:%S}" if self.down_since else ""
        why = f": {self.error}" if self.error else ""
        return (
            f"this machine is a node of {hub}, and its link to the hub is down (reconnecting{since}{why}), so "
            "other machines and their sessions are not listed. They are still there: try again in a few seconds"
        )

    def ask(self, method: str, params: dict[str, Any], timeout: float = ASK_SECONDS) -> Any:
        """Something only the hub answers (`protocol.HUB_METHODS`), asked by this node; None when this
        daemon is no node. Unavailable while it has no link, or its hub is too old to answer."""
        if self.store.load() is None:
            return None
        session, loop = self._session, self._loop
        if not self.connected and time.monotonic() - self.started < STARTING_SECONDS:
            deadline = time.monotonic() + LINK_WAIT_SECONDS  # just started: its link is likely a moment away
            while not self.connected and time.monotonic() < deadline:
                time.sleep(0.2)
            session, loop = self._session, self._loop
        if session is None or loop is None or not self.connected:
            raise NotSent(self.link_down())
        if (self.hub_protocol or 1) < 2:
            joined = self.store.load()
            raise NotSent(
                f"this machine is a node of the hub {joined.url if joined else ''}, which runs an older muxtower "
                "that answers no team tools: update the hub; other machines are not listed here"
            )
        asked = asyncio.run_coroutine_threadsafe(session.asks.call(method, params, timeout), loop)
        try:
            return asked.result(timeout + 5)
        except Invalid as exc:
            if "unknown method" in str(exc):
                raise Unavailable(f"the hub runs an older muxtower that does not answer {method}: update it") from exc
            raise

    def team_tool(self, tool: str, arguments: dict[str, Any], session_id: str | None) -> str | None:
        """A team tool one of this node's sessions called, answered by the hub (which sees every session);
        None when this daemon is no node. Unavailable when the hub cannot answer it now."""
        if (
            tool == "start_session"
            and (arguments.get("account_id") is not None or arguments.get("resume") is not None)
            and self.store.load() is not None
            and not self.hub_accounts
        ):
            raise NotSent("the hub does not advertise account selection")
        wait = START_ASK_SECONDS if tool == "start_session" else ASK_SECONDS
        # `owner`: whether the caller here is a device (the owner), so the hub types its words unchecked; a hub
        # from before it ignores it. Its caller is this thread's own: forwarded from inside its tool call.
        params = {"tool": tool, "arguments": arguments, "session_id": session_id, "owner": CALLER.get().is_owner}
        result = self.ask("team_tool", params, wait)
        if result is None and self.store.load() is None:
            return None
        return str((result or {}).get("text", ""))
