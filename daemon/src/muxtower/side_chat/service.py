"""Per-session side chat service: gathers context, invokes the session's runtime CLI, persists history."""

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import uuid4

from muxtower.agents.account_models import AccountBinding
from muxtower.errors import Conflict, Invalid, NotFound, Unavailable
from muxtower.nodes.source import NodeOutdated
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.models import ConversationItem, Session
from muxtower.side_chat.context import INSTRUCTIONS, build_payload, format_session_context
from muxtower.side_chat.models import AskSideChat, SideChatMessage, SideChatReply, SideChatRole, SideChatThread
from muxtower.side_chat.ports import SideChatRunner, SideChatStore

logger = logging.getLogger("muxtower.side_chat")


class SideChatService:
    def __init__(
        self,
        directory: SessionDirectory,
        store: SideChatStore,
        runner: SideChatRunner,
        runtimes: Callable[[], dict[str, Runtime]],
        remote_ask: Callable[[str, str, str, str], str] | None = None,
    ) -> None:
        self.directory = directory
        self.store = store
        self.runner = runner
        self._runtimes = runtimes
        self._remote_ask = remote_ask
        self._lock = threading.Lock()
        self._in_flight: dict[str, tuple[str, AskSideChat]] = {}

    def available(self, session: Session) -> bool:
        runtime = self._runtimes().get(session.runtime)
        return runtime is not None and runtime.config.side_chat is not None

    def thread(self, session_id: str) -> SideChatThread:
        self.directory.get(session_id)
        with self._lock:
            messages = self.store.list(session_id)
            in_flight = self._in_flight.get(session_id)
            pending = in_flight[1] if in_flight is not None else None
        return SideChatThread(session_id=session_id, messages=messages, pending=pending)

    def clear(self, session_id: str) -> None:
        self.directory.get(session_id)
        with self._lock:
            if session_id in self._in_flight:
                raise Conflict("side chat is currently answering a question")
            self.store.clear(session_id)

    def ask_local(self, session_id: str, runtime_name: str, instructions: str, payload: str) -> str:
        """Runs a side-chat prompt locally on this machine (used directly and by `NodeApi` for hub requests)."""
        runtime = self._runtimes().get(runtime_name)
        if runtime is None or runtime.config.side_chat is None:
            raise Conflict(f"side chat is not configured for {runtime_name}")
        account = self._account_of(session_id)
        return self.runner.ask(runtime.config, instructions, payload, account=account)

    def ask(self, session_id: str, body: AskSideChat) -> SideChatReply:
        session = self.directory.get(session_id)
        if session.offline:
            raise Conflict(f"{session.node or 'its computer'} is offline")
        question = body.question.strip()
        if not question:
            raise Invalid("question cannot be empty")
        quote = body.quote.strip() if body.quote else None
        quote = quote or None

        pending = AskSideChat(question=question, quote=quote)
        token = uuid4().hex
        with self._lock:
            if session_id in self._in_flight:
                raise Conflict("side chat is already answering a question")
            self._in_flight[session_id] = (token, pending)

        try:
            history = self.store.list(session_id)
            context = self._context_of(session)
            payload = build_payload(
                session_name=session.name,
                context=context,
                history=history,
                quote=quote,
                question=question,
            )
            answer = self._dispatch(session, INSTRUCTIONS, payload)

            now = datetime.now(UTC)
            user_msg = SideChatMessage(
                id=f"sc_{uuid4().hex[:12]}",
                role=SideChatRole.USER,
                content=question,
                quote=quote,
                created_at=now,
            )
            assistant_msg = SideChatMessage(
                id=f"sc_{uuid4().hex[:12]}",
                role=SideChatRole.ASSISTANT,
                content=answer,
                created_at=datetime.now(UTC),
            )
            with self._lock:
                self.store.append(session_id, user_msg)
                self.store.append(session_id, assistant_msg)
                current = self._in_flight.get(session_id)
                if current is not None and current[0] == token:
                    del self._in_flight[session_id]
                messages = self.store.list(session_id)
        finally:
            with self._lock:
                current = self._in_flight.get(session_id)
                if current is not None and current[0] == token:
                    del self._in_flight[session_id]

        return SideChatReply(
            user_message=user_msg,
            assistant_message=assistant_msg,
            messages=messages,
        )

    def _dispatch(self, session: Session, instructions: str, payload: str) -> str:
        if session.node is not None and not session.archived_at and self._remote_ask is not None:
            try:
                return self._remote_ask(session.id, session.runtime, instructions, payload)
            except NodeOutdated:
                if not self.available(session):
                    raise Conflict("update the node to use side chat on its sessions") from None
        return self.ask_local(session.id, session.runtime, instructions, payload)

    def _account_of(self, session_id: str) -> AccountBinding | None:
        record = self.directory.local.repo.get(session_id)
        return record.account if record is not None else None

    def _context_of(self, session: Session) -> str:
        items: list[ConversationItem] = []
        screen: str | None = None
        if session.capabilities.conversation:
            try:
                items = list(self.directory.conversation(session.id, 0, 40).items)
            except (Conflict, NotFound, Unavailable) as exc:
                logger.debug("side chat skipped conversation context for %s: %s", session.id, exc)
        if not items and session.capabilities.screen:
            try:
                screen = self.directory.screen(session.id, 120).text
            except (Conflict, NotFound, Unavailable) as exc:
                logger.debug("side chat skipped screen context for %s: %s", session.id, exc)
        return format_session_context(items, screen)
