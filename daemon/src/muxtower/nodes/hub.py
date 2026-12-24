"""The nodes joined to this daemon (it is their hub): who they are, whether they are connected, and what
they last reported.

A node joins with a pairing code (`claim`) and gets a token of its own, which opens its link and nothing
else: a node is not a device and cannot use the API. While linked it reports its sessions whole on every
change; the last report is kept in SQLite, so after a restart here, or while the node sleeps, its
sessions are still listed, offline. Events from links arrive on the event loop; reads come from request
threads too, so the state is guarded by a lock that is never held across I/O."""

import asyncio
import hashlib
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from muxtower import __version__
from muxtower.errors import Conflict, NotFound, Unavailable
from muxtower.infra.bus import EventBus
from muxtower.nodes.link import NodeLink
from muxtower.nodes.models import NodeInfo
from muxtower.nodes.protocol import CLOSE_REVOKED, OLDEST, Hello, agree
from muxtower.nodes.repository import NodeRecord, NodeRepository
from muxtower.nodes.update import newer
from muxtower.runtimes.icons import RuntimeIcons, checked_icon
from muxtower.runtimes.models import RuntimeInfo
from muxtower.sessions.models import Conversation, ConversationItem, ConversationNews, Listing, Session
from muxtower.terminal.patches import ScreenFeed
from muxtower.usage.models import MachineUsage

logger = logging.getLogger("muxtower.nodes")


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def slug(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-")
    return cleaned or "node"


CATCH_UP_SECONDS = (0.0, 2.0, 5.0, 15.0)  # waits before each try at reading a watched conversation again
CATCH_UP_ITEMS = 100  # as a conversation subscription starts with
USAGE_STALE_SECONDS = 60.0  # a node reports what it uses every 10 s


@dataclass(eq=False)
class Node:
    record: NodeRecord
    sessions: dict[str, Session] = field(default_factory=dict)  # by the node's own ids
    link: NodeLink | None = None
    screens: dict[str, list[int]] = field(default_factory=dict)  # watched here: local id -> histories
    usage: MachineUsage | None = None  # what its daemon uses, as it last said (`usage/`)
    usage_at: float = 0.0  # monotonic
    home_folder: str | None = None
    default_folder: str | None = None  # where a session given no folder starts there, as it last said

    @property
    def online(self) -> bool:
        return self.link is not None and not self.link.closed


def _parse(raw: list[dict[str, Any]], name: str) -> dict[str, Session]:
    sessions: dict[str, Session] = {}
    for item in raw:
        try:
            session = Session.model_validate(item)
        except ValidationError as exc:  # a newer node may send what this daemon cannot read yet
            logger.warning("skipping a session from %s: %s", name, exc.errors()[0]["msg"])
            continue
        sessions[session.id] = session
    return sessions


class Nodes:
    def __init__(self, repo: NodeRepository, bus: EventBus) -> None:
        self.repo = repo
        self.bus = bus
        self._lock = threading.Lock()
        # What links report is kept from a thread of its own, newest last: never on the event loop, which
        # would stop every node's link (and the API) while the database is slow or its lock taken.
        self._saver = ThreadPoolExecutor(1, thread_name_prefix="node-saves")
        self._unsaved: dict[str, tuple[NodeRecord, Future[None]]] = {}
        self.nodes = {r.name: Node(r, _parse(r.sessions, r.name)) for r in repo.list()}
        self.loop: asyncio.AbstractEventLoop | None = None  # the loop links run on, once one connects
        # The id a node's session is listed under here, or None when another copy of it is the one listed
        # (`NodeSource.listed_as`): its events go out under the id clients know, or not at all.
        self.listed_as: Callable[[str, Session], str | None] = lambda node, s: f"{node}~{s.id}"
        self.linked: list[Callable[[str], None]] = []  # told a node's name each time it connects (event loop)
        self.plans: Callable[[str, Any], None] | None = None  # a node's `plan_usage` event (event loop)
        self.security: Callable[[str, Any], None] | None = None  # a node's `security` event (event loop)
        self.removed: list[Callable[[str], None]] = []  # told a node's name when it is removed
        # Names a new node may not take besides the nodes' own (lowercased): the hub's name and every machine's label
        # (`nodes/labels.py`), so a name or a label always means one machine.
        self.taken: Callable[[], set[str]] = set
        # A node's session that it no longer lists, as it was listed here (`notify/ended.py`; event loop).
        self.vanished: Callable[[Session], None] = lambda _: None
        self.icons: RuntimeIcons | None = None  # where the marks its nodes' runtimes have go, to be served here

        # --- membership ---------------------------------------------------------------------------
        self.screen_feed = ScreenFeed()  # the monitor's, set by the app

    def persist(self, record: NodeRecord) -> "Future[None]":
        """Keeps what `record` holds now, from the saver thread (any thread; never waits): done once it, or
        something newer for the same node, is written."""
        snapshot = replace(record)  # its lists are replaced, never changed in place
        with self._lock:
            queued = self._unsaved.get(record.name)
            done: Future[None] = queued[1] if queued else Future()
            self._unsaved[record.name] = (snapshot, done)
        if queued is None:
            self._saver.submit(self._save, record.name)
        return done

    def _save(self, name: str) -> None:
        with self._lock:
            snapshot, done = self._unsaved.pop(name)
        try:
            self.repo.save(snapshot)
        except Exception as exc:
            logger.exception("could not keep what %s reported", name)
            done.set_exception(exc)
        else:
            done.set_result(None)

    def flush(self, timeout: float = 10) -> None:
        """Waits until what was handed to `persist` so far is written (tests, shutdown)."""
        self._saver.submit(lambda: None).result(timeout)

    def claim(self, wanted: str) -> tuple[str, str]:
        """A new node named after `wanted` (made unique): (its name, its token, shown once)."""
        token = "mxn_" + secrets.token_urlsafe(32)
        with self._lock:
            base, n = slug(wanted), 2
            name = base
            taken = self.taken()
            while name in self.nodes or name.lower() in taken:
                name, n = f"{base}-{n}", n + 1
            record = NodeRecord(name=name, token_hash=token_hash(token), joined_at=datetime.now(UTC))
            self.repo.add(record)
            self.nodes[name] = Node(record)
        return name, token

    def authenticate(self, token: str) -> str | None:
        if not token:
            return None
        presented = token_hash(token)
        with self._lock:
            return next(
                (n for n, node in self.nodes.items() if secrets.compare_digest(node.record.token_hash, presented)), None
            )

    def revoke(self, name: str) -> None:
        with self._lock:
            node = self.nodes.pop(name, None)
        if node is None:
            raise NotFound(f"no node named {name}")
        self.repo.delete(name)
        if node.link is not None and self.loop is not None:
            self.loop.call_soon_threadsafe(node.link.close, CLOSE_REVOKED)
        if self.icons is not None:
            self.icons.forget(name)
        for listener in self.removed:
            listener(name)
        self.bus.publish("sessions", None)

    def infos(self) -> list[NodeInfo]:
        with self._lock:
            return [self._info(name, node) for name, node in sorted(self.nodes.items())]

    @staticmethod
    def _info(name: str, node: Node) -> NodeInfo:
        # Archived sessions are counted apart: a machine keeps them by the hundred, and they run nothing.
        archived = sum(1 for s in node.sessions.values() if s.listing is Listing.ARCHIVED)
        return NodeInfo(
            name=name,
            online=node.online,
            version=node.record.version,
            update=__version__ if newer(__version__, node.record.version) else None,
            joined_at=node.record.joined_at,
            last_seen=None if node.online else node.record.last_seen,
            sessions=len(node.sessions) - archived,
            archived=archived,
            runtimes=[RuntimeInfo.model_validate(r) for r in node.record.runtimes],
            reported_url=node.record.reported_url,
            direct_url=node.record.direct_url,
            default_folder=node.default_folder,
            home_folder=node.home_folder,
            accounts=node.link.accounts if node.online and node.link else None,
        )  # fmt: skip

    def set_default_folder(self, name: str, folder: str | None) -> None:
        """What a node now says its default folder is (its settings changed from the hub)."""
        with self._lock:
            if node := self.nodes.get(name):
                node.default_folder = folder

    def set_default_modes(self, name: str, modes: dict[str, str]) -> None:
        """Updates each advertised runtime's `default_mode` right after a node's `launch.mode` changes."""
        with self._lock:
            node = self.nodes.get(name)
            if node is None:
                return
            updated: list[dict[str, Any]] = []
            changed = False
            for raw in node.record.runtimes:
                item = dict(raw)
                rt_name = str(item.get("name") or "")
                want = modes.get(rt_name, "agent")
                if item.get("default_mode") != want:
                    item["default_mode"] = want
                    changed = True
                updated.append(item)
            if not changed:
                return
            node.record.runtimes = updated
        self.persist(node.record)

    def all(self) -> dict[str, Node]:
        with self._lock:
            return dict(self.nodes)

    def remember(self, node: Node, session: Session) -> None:
        """A session the node just started, listed before its node's next report comes."""
        with self._lock:
            node.sessions = {**node.sessions, session.id: session}

    def watch(self, node: Node, session_id: str, history: int, watching: bool) -> None:
        """Which of the node's screens are watched here (to watch again after a reconnect)."""
        with self._lock:
            histories = node.screens.setdefault(session_id, [])
            if watching:
                histories.append(history)
            elif history in histories:
                histories.remove(history)
            if not histories:
                node.screens.pop(session_id, None)

    def node(self, name: str) -> Node:
        with self._lock:
            found = self.nodes.get(name)
        if found is None:
            raise NotFound(f"no node named {name}")
        return found

    def link_of(self, name: str) -> NodeLink:
        node = self.node(name)
        if not node.online or node.link is None:
            raise Conflict(f"{name} is offline")
        return node.link

    # --- links (event loop) -------------------------------------------------------------------

    async def attach(self, name: str, link: NodeLink, hello: Hello) -> None:
        """A node connected (a newer link replaces an older one): `take`, then `welcome`, waited for."""
        if (watched := self.take(name, link, hello)) is not None:
            await self.welcome(name, link, watched)

    def take(self, name: str, link: NodeLink, hello: Hello) -> dict[str, list[int]] | None:
        """On the event loop, at once: the link is this node's now (an older one is closed). The screens it had
        watched, for `welcome`; None for a node this hub does not know."""
        self.loop = asyncio.get_running_loop()
        with self._lock:
            node = self.nodes.get(name)
            if node is None:
                return None
            old, node.link = node.link, link
            node.record.version = hello.version
            node.record.runtimes = [r.model_dump(mode="json") for r in hello.runtimes]
            node.record.platform = hello.platform or node.record.platform
            node.record.reported_url = hello.url
            node.default_folder = hello.default_folder
            node.home_folder = hello.home_folder
            link.accounts = hello.accounts
            link.launch_prefs = hello.launch_prefs
            link.protocol_version = agree(hello.protocol, hello.oldest) or OLDEST
            if self.icons is not None:  # checked here, few and small: on the loop with the rest of the hello
                checked = [checked_icon(frame.svg.encode(), f"from node {name}") for frame in hello.icons]
                self.icons.replace(name, [icon for icon in checked if icon])
            node.record.last_seen = datetime.now(UTC)
            watched = {sid: list(h) for sid, h in node.screens.items()}
        if old is not None:
            old.close()
        self.persist(node.record)
        logger.info("node %s connected (%s)", name, hello.version)
        for told in self.linked:
            told(name)
        self.bus.publish("sessions", None)
        return watched

    async def welcome(self, name: str, link: NodeLink, watched: dict[str, list[int]]) -> None:
        """What a new link is asked first: screens watched again, devices revoked while it was away. It waits on
        the node's answers and the database, so the link's frames must be read meanwhile: the hub runs it beside
        its reading (`routes.py`), never before it (an unread frame stops the reading, and the node's pings)."""
        for session_id, histories in watched.items():
            for history in histories:
                await link.notify("watch_screen", {"session_id": session_id, "history": history})
        # Devices revoked while it was away (`direct.py`); the database off the event loop.
        for token_name in await asyncio.to_thread(self.repo.revocations, name):
            try:
                await link.call("revoke_token", {"name": token_name}, 20)
            except Exception as exc:  # noqa: BLE001 - an older node made none; tried again next time otherwise
                if "unknown method" not in str(exc):
                    logger.warning("could not revoke %s on %s yet: %s", token_name, name, exc)
                    continue
            await asyncio.to_thread(self.repo.revoked, name, token_name)
        await self.catch_up(name, link)

    async def catch_up(self, name: str, link: NodeLink) -> None:
        """Conversations watched here are read again over a new link: what the node told while it was down never
        came, and a node that restarted follows none of them until asked. One it cannot read yet (it has just
        started) is asked again."""
        watched = set(self.bus.subscribed("conversation:"))
        with self._lock:
            node = self.nodes.get(name)
            sessions = list(node.sessions.values()) if node else []
        left: dict[str, str] = {}  # the node's id → the id it is listed as here
        for session in sessions if watched else []:
            listed = self.listed_as(name, session)
            if listed is not None and f"conversation:{listed}" in watched:
                left[session.id] = listed
        for wait in CATCH_UP_SECONDS:
            if not left or link.closed:
                return
            await asyncio.sleep(wait)
            for session_id in list(left):
                params = {"session_id": session_id, "after": 0, "limit": CATCH_UP_ITEMS}
                try:
                    said = Conversation.model_validate(await link.call("conversation", params, 20))
                except (NotFound, Conflict, Unavailable):
                    continue
                except Exception as exc:  # noqa: BLE001 - the app's own check still reads it
                    logger.warning("could not read a conversation on %s again: %s", name, exc)
                    del left[session_id]
                    continue
                self.bus.publish(f"conversation:{left.pop(session_id)}", ConversationNews(said.items, said.thread))

    def detach(self, name: str, link: NodeLink) -> None:
        link.close()
        with self._lock:
            node = self.nodes.get(name)
            if node is None or node.link is not link:
                return
            node.link = None
            node.record.last_seen = datetime.now(UTC)
        self.persist(node.record)
        logger.info("node %s disconnected", name)
        self.bus.publish("sessions", None)

    def on_event(self, name: str, kind: str, data: Any) -> None:
        if kind == "sessions" and isinstance(data, list):
            self._sessions(name, data)
        elif kind in ("conversation", "screen") and isinstance(data, dict):
            self._forward(name, data, kind)
        elif kind == "fresh_start_failed" and isinstance(data, dict):
            self._fresh_start_failed(name, data)
        elif kind == "running" and isinstance(data, list):
            self._running(name, data)
        elif kind == "runtimes" and isinstance(data, list):
            self._runtimes(name, data)
        elif kind == "usage" and isinstance(data, dict):
            self._usage(name, data)
        elif kind == "plan_usage" and self.plans is not None:
            self.plans(name, data)
        elif kind == "security" and self.security is not None:
            self.security(name, data)

    def tell_all(self, kind: str, data: Any) -> None:
        """From any thread: an event to every node linked now."""
        loop = self.loop
        if loop is None:
            return
        with self._lock:
            links = [n.link for n in self.nodes.values() if n.link is not None]
        for link in links:
            asyncio.run_coroutine_threadsafe(link.tell(kind, data), loop)

    def _usage(self, name: str, data: dict[str, Any]) -> None:
        try:
            usage = MachineUsage.model_validate(data).model_copy(update={"machine": name})
        except ValidationError:
            return
        with self._lock:
            if node := self.nodes.get(name):
                node.usage, node.usage_at = usage, time.monotonic()

    def usages(self) -> list[MachineUsage]:
        """What each node's daemon last said it uses; stale when that is old or the node is offline."""
        now = time.monotonic()
        with self._lock:
            known = [(n, n.usage) for n in self.nodes.values() if n.usage is not None]
        return [
            u.model_copy(update={"stale": not n.online or now - n.usage_at > USAGE_STALE_SECONDS}) for n, u in known
        ]

    def _running(self, name: str, raw: list[dict[str, Any]]) -> None:
        with self._lock:
            node = self.nodes.get(name)
            if node is None or node.record.running == raw:
                return
            node.record.running = raw
        self.persist(node.record)
        self.bus.publish("sessions", None)

    def _runtimes(self, name: str, raw: list[Any]) -> None:
        try:
            validated = [RuntimeInfo.model_validate(item).model_dump(mode="json") for item in raw]
        except ValidationError:
            logger.warning("node %s sent an invalid runtimes advertisement", name)
            return
        with self._lock:
            node = self.nodes.get(name)
            if node is None or node.record.runtimes == validated:
                return
            node.record.runtimes = validated
        self.persist(node.record)

    def remember_launch_prefs(
        self, name: str, runtime: str, *, model: str | None = None, effort: str | None = None
    ) -> None:
        """Optimistically updates a node's advertised default_model/default_effort right after an owner start."""
        with self._lock:
            node = self.nodes.get(name)
            if node is None:
                return
            updated: list[dict[str, Any]] = []
            changed = False
            for raw in node.record.runtimes:
                item = dict(raw)
                if item.get("name") == runtime:
                    if model is not None:
                        next_model = model.strip()
                        next_model_val = None if not next_model or next_model == "agent" else next_model
                        if item.get("default_model") != next_model_val:
                            item["default_model"] = next_model_val
                            changed = True
                    if effort is not None:
                        next_effort = effort.strip()
                        next_effort_val = None if not next_effort or next_effort == "agent" else next_effort
                        if item.get("default_effort") != next_effort_val:
                            item["default_effort"] = next_effort_val
                            changed = True
                updated.append(item)
            if not changed:
                return
            node.record.runtimes = updated
        self.persist(node.record)

    def _sessions(self, name: str, raw: list[dict[str, Any]]) -> None:
        fresh = _parse(raw, name)
        with self._lock:
            node = self.nodes.get(name)
            earlier = dict(node.sessions) if node is not None else {}
        # Under the ids listed here, while they are still listed.
        gone = [
            s.model_copy(update={"id": listed})
            for sid, s in earlier.items()
            if sid not in fresh and (listed := self.listed_as(name, s)) is not None
        ]
        with self._lock:
            node = self.nodes.get(name)
            if node is None:
                return
            before, node.sessions = node.sessions, fresh
            node.record.sessions = raw
            node.record.last_seen = datetime.now(UTC)
        self.persist(node.record)
        for session in fresh.values():
            prior = before.get(session.id)
            # Not on first sight (like every source): no alerts for prompts that were there before.
            listed = self.listed_as(name, session)
            if listed and session.needs_attention and prior is not None and prior.state != session.state:
                self.bus.publish(f"attention:{listed}", None)
        for last in gone:
            try:
                self.vanished(last)
            except Exception:
                logger.exception("after %s let go of a session", name)
        self.bus.publish("sessions", None)

    def _fresh_start_failed(self, name: str, data: dict[str, Any]) -> None:
        """A fresh start of one of its sessions failed there: told to the owner here, under the id listed here."""
        with self._lock:
            node = self.nodes.get(name)
            session = node.sessions.get(str(data.get("session_id"))) if node else None
        listed = self.listed_as(name, session) if session else None
        if listed is not None:
            self.bus.publish(f"fresh_start_failed:{listed}", str(data.get("why") or "")[:300])

    def _forward(self, name: str, data: dict[str, Any], kind: str) -> None:
        with self._lock:
            node = self.nodes.get(name)
            session = node.sessions.get(str(data.get("session_id"))) if node else None
        listed = self.listed_as(name, session) if session else None
        if listed is None:
            return
        topic = f"{kind}:{listed}"
        if kind == "screen":
            self.screen_feed.publish(self.bus, listed, str(data.get("ansi", "")))  # patches worked out here
            return
        try:
            items = [ConversationItem.model_validate(i) for i in data.get("items") or []]
        except ValidationError:
            return
        thread = data.get("thread")  # an older node tells none
        self.bus.publish(topic, ConversationNews(items, thread if isinstance(thread, str) else None))
