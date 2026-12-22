"""What one OpenCode server says about its pane, kept, and its events translated into `LinkedEvent`s
(`hooks/linked.py`): the one place OpenCode's event names are read.

**Current session.** OpenCode does not say which session its TUI shows, so the most recent activity decides: the
root session (no parent) of the latest `session.created`, `session.status` busy or retry, or `message.updated`
by the user. Its child sessions (subagents: a parent chain up to it) are folded in: their requests are the
pane's. Events of other sessions are kept (a later switch shows their state) but say nothing now. If a later
OpenCode says what its TUI shows, `current` is the one place to read it.

**Only this server's sessions.** Every OpenCode on a project shares one database, so the sessions a server lists
are other panes' and past runs' too: a pane's current session is only one its own server said something of (an
event on its stream: it created it, works on it, or a message of it changed; or its own status or requests, which
each OpenCode keeps in its process). Until then it has none (`None`): a first message is typed into its TUI, which
then shows it. A TUI that reopened an older session (`--continue`) says nothing of it until it is used: it is not
taken from the list, and becomes current with its first activity here.

**Pushes once per request.** A request (`per_…`, `que_…`) raised as attention is remembered until its reply, or a
resync that no longer finds it: a resync that finds it again sets the state but asks for no second push.

Thread-safety: used from its link's thread only (its events and its resync), and read by the linker under its lock.
"""

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from muxtower.agent_text import truncate
from muxtower.errors import NotFound
from muxtower.hooks.linked import LinkedEvent, LinkedKind
from muxtower.runtimes.models import PendingQuestion, QuestionOption
from muxtower.sessions.models import ConversationItem, ConversationItemKind, ItemStatus
from muxtower.sources.opencode.actions import PERMISSION_OPTIONS
from muxtower.sources.opencode.items import OpenCodeItems
from muxtower.sources.opencode.ports import Event, Resync, ServerPort

logger = logging.getLogger("muxtower.linked")
ABORTED = "MessageAbortedError"  # session.error's name for a turn the owner stopped
RESYNC_EVENTS = frozenset({"server.instance.disposed", "global.disposed"})
QUIET_EVENTS = frozenset({"server.connected", "server.heartbeat", "session.compacted", "session.diff", "todo.updated"})
SESSIONS_LISTED = 20
MESSAGES_READ = 200  # a resync reads the current session's latest this many messages
ASSISTANT_KEPT = 5000  # ids of the agent's messages remembered (for which text is a reply)
LEARNED_AT_MOST = 20  # lookups of sessions a resync did not list, per resync


@dataclass
class Asked:
    session_id: str
    event: LinkedEvent


@dataclass
class OpenCodeTracker:
    parents: dict[str, str | None] = field(default_factory=dict)  # session → its parent
    busy: set[str] = field(default_factory=set)
    pending: dict[str, Asked] = field(default_factory=dict)  # request id → what it asks, in asked order
    replies: dict[str, str] = field(default_factory=dict)  # root session → the latest text it wrote
    current: str | None = None
    activity: int = 0  # signs of a session at work or started (`_activity`): the linker sees one came
    mine: set[str] = field(default_factory=set)  # root sessions this server said something of: current is one
    raised: set[str] = field(default_factory=set)  # request ids already pushed
    assistant: set[str] = field(default_factory=set)  # ids of the agent's own messages (not the owner's)
    items: OpenCodeItems | None = None  # the current session's conversation
    news: dict[int, ConversationItem] = field(default_factory=dict)  # items new or changed since taken
    streamed: bool = False  # the news is only more of a streaming part: may wait a moment
    want_load: str | None = None  # a session switched to, whose conversation is not read yet
    _unknown: set[str] = field(default_factory=set)

    # --- the tree ----------------------------------------------------------------------------------------------

    def root_of(self, session_id: str) -> str:
        seen = {session_id}
        while (parent := self.parents.get(session_id)) and parent not in seen:
            seen.add(parent)
            session_id = parent
        return session_id

    def _shown(self, session_id: str | None) -> bool:
        return session_id is not None and self.current is not None and self.root_of(session_id) == self.current

    def _activity(self, session_id: str) -> list[LinkedEvent]:
        """`session_id` was active: its root is the current session from now on. A switch says the new one's
        state at once (what it asks, else whether it works)."""
        root = self.root_of(session_id)
        self.activity += 1
        self.mine.add(root)
        if root == self.current:
            return []
        self._show(root)
        return self.snapshot(turn_end=False)

    def _show(self, root: str | None) -> None:
        """`root` is the current session from now on: its conversation is read anew."""
        self.current = root
        self.items = OpenCodeItems(root) if root else None
        self.want_load = root
        self.news.clear()

    def _news(self, *items: ConversationItem | None, streamed: bool = False) -> None:
        was_quiet = not self.news
        for item in items:
            if item is not None:
                self.news[item.seq] = item
        self.streamed = streamed and (self.streamed or was_quiet)

    def has_news(self) -> tuple[bool, bool]:
        return bool(self.news), self.streamed

    def take_news(self) -> tuple[str | None, list[ConversationItem], bool]:
        """(its thread, the items new or changed since last taken, whether only streamed text changed)."""
        news, streamed = [self.news[s] for s in sorted(self.news)], self.streamed
        self.news.clear()
        self.streamed = False
        return (self.items.thread if self.items else None), news, streamed

    def load(self, client: ServerPort) -> None:
        """Blocking. The current session's conversation read whole (its latest `MESSAGES_READ` messages)."""
        thread = self.want_load
        self.want_load = None
        if thread is None or self.items is None or self.items.thread != thread:
            return
        try:
            found = client.request("GET", f"/session/{thread}/message?limit={MESSAGES_READ}")
        except NotFound:  # gone meanwhile (deleted in the TUI): an empty conversation until another shows
            found = []
        self._news(*self.items.load(found))

    def conversation(self, after: int, limit: int) -> tuple[str | None, list[ConversationItem], int]:
        if self.items is None:
            return None, [], 0
        return self.items.thread, self.items.after(after, limit), self.items.latest_seq

    @property
    def numbering(self) -> str | None:
        return self.items.numbering if self.items else None

    def image(self, seq: int, index: int) -> str | None:
        return self.items.image(seq, index) if self.items else None

    # --- what the current session is now -----------------------------------------------------------------------

    def snapshot(self, turn_end: bool = True) -> list[LinkedEvent]:
        """The current session's state as one event: its oldest pending request, else busy, else (if `turn_end`)
        idle. A switch to an idle session says nothing: it did not just finish a turn."""
        for asked in self.pending.values():
            if self._shown(asked.session_id):
                return [asked.event]
        if any(self._shown(s) for s in self.busy):
            return [LinkedEvent(LinkedKind.TURN_STARTED)]
        return (
            [LinkedEvent(LinkedKind.TURN_ENDED, last_message=self.replies.get(self.current or ""))] if turn_end else []
        )

    def shown_request(self) -> str | None:
        return next((r for r, asked in self.pending.items() if self._shown(asked.session_id)), None)

    def busy_session(self) -> str | None:
        """The session to stop: the current one when it works, else a subagent of it that does."""
        if self.current in self.busy:
            return self.current
        return next((s for s in sorted(self.busy) if self._shown(s)), None)

    def forget(self, request_id: str) -> None:
        self.pending.pop(request_id, None)

    def pushes(self, event: LinkedEvent) -> bool:
        """Whether entering attention for `event` is news: once per request."""
        if event.request_id is None:
            return True
        if event.request_id in self.raised:
            return False
        self.raised.add(event.request_id)
        return True

    # --- events ------------------------------------------------------------------------------------------------

    def event(self, event: Event) -> list[LinkedEvent]:
        """What `event` says of the current session, translated; Resync when the server was reset."""
        kind, p = event.type, event.properties
        if kind in RESYNC_EVENTS:
            raise Resync
        if kind in ("session.created", "session.updated"):
            info = _obj(p.get("info"))
            if isinstance(sid := info.get("id"), str):
                parent = info.get("parentID")
                self.parents[sid] = parent if isinstance(parent, str) else None
                if kind == "session.created" and self.parents[sid] is None:
                    return self._activity(sid)
            return []
        sid = _str(p.get("sessionID"))
        if kind == "session.status" and sid:
            status = _obj(p.get("status"))
            if status.get("type") in ("busy", "retry"):
                self.busy.add(sid)
                switched = self._activity(sid)
                if switched or not self._shown(sid):
                    return switched
                detail = f"retrying (attempt {status.get('attempt')})" if status.get("type") == "retry" else None
                return [LinkedEvent(LinkedKind.TURN_STARTED, detail=detail)]
            if status.get("type") == "idle":
                return self._idle(sid)
            return []
        if kind == "session.idle" and sid:
            return self._idle(sid)
        if kind == "session.error":
            return self._error(sid, p.get("error"))
        if kind == "message.updated":
            info = _obj(p.get("info"))
            s = info.get("sessionID")
            if info.get("role") == "assistant" and isinstance(info.get("id"), str):
                if len(self.assistant) > ASSISTANT_KEPT:
                    self.assistant.clear()  # only the latest matter: a turn's own
                self.assistant.add(info["id"])
            said = self._activity(s) if info.get("role") == "user" and isinstance(s, str) else []
            if self.items is not None and s == self.items.thread:
                self._news(*self.items.message(info))
            return said
        if kind == "message.part.delta":
            if self.items is not None and p.get("sessionID") == self.items.thread:
                self._news(self.items.delta(p), streamed=True)
            return []
        if kind == "message.part.updated":
            part = _obj(p.get("part"))
            s, text = part.get("sessionID"), part.get("text")
            if (
                part.get("type") == "text"
                and isinstance(s, str)
                and isinstance(text, str)
                and not part.get("synthetic")
                and part.get("messageID") in self.assistant
                and self.parents.get(s) is None
            ):
                self.replies[s] = text  # a root's agent's own words: what its turn said
            if self.items is not None and s == self.items.thread:
                self._news(self.items.part(part))
            return []
        if kind == "permission.asked":
            return self._asked(_permission(p))
        if kind == "question.asked":
            return self._asked(_question(p))
        if kind in ("permission.replied", "question.replied", "question.rejected"):
            request = p.get("requestID")
            if self.items is not None and isinstance(request, str):
                self._news(self.items.resolve(request, _resolved(kind, p.get("reply"))))
            asked = self.pending.pop(request, None) if isinstance(request, str) else None
            self.raised.discard(request or "")
            if asked is None or not self._shown(asked.session_id):
                return []
            still = self.snapshot(turn_end=False)
            return still if still and still[0].request_id else [LinkedEvent(LinkedKind.ANSWERED, request_id=request)]
        if kind not in QUIET_EVENTS and not kind.startswith(("message.", "lsp.", "file.", "installation.", "tui.")):
            if kind not in self._unknown:
                self._unknown.add(kind)
                logger.debug("OpenCode event %s: not read", kind)
        return []

    def _idle(self, sid: str) -> list[LinkedEvent]:
        was_busy = sid in self.busy
        self.busy.discard(sid)
        for request in [r for r, a in self.pending.items() if a.session_id == sid]:
            del self.pending[request]  # an idle session asks nothing (the request was cancelled with its turn)
        if not self._shown(sid) or not was_busy:
            return []
        if any(self._shown(s) for s in self.busy):  # a subagent ended, its parent works on
            return []
        return [LinkedEvent(LinkedKind.TURN_ENDED, last_message=self.replies.get(self.current or ""))]

    def _error(self, sid: str | None, error: Any) -> list[LinkedEvent]:
        name = _obj(error).get("name")
        if sid is not None and not self._shown(sid):
            return []
        if name == ABORTED:
            if sid is not None:
                self.busy.discard(sid)
            return [LinkedEvent(LinkedKind.TURN_ENDED, interrupted=True)]
        message = _obj(_obj(error).get("data")).get("message")
        said = ": ".join(str(x) for x in (name, message) if isinstance(x, str) and x) or "error"
        return [LinkedEvent(LinkedKind.ERROR, error=truncate(said))]

    def _asked(self, asked: Asked | None) -> list[LinkedEvent]:
        if asked is None or asked.event.request_id is None:
            return []
        self.pending[asked.event.request_id] = asked
        if not self._shown(asked.session_id):
            return []
        self._prompt_item(asked)
        first = self.snapshot(turn_end=False)
        return [asked.event] if first and first[0] is asked.event else []

    # --- resync --------------------------------------------------------------------------------------------------

    def adopt(self, session_id: str) -> None:
        self.mine.add(session_id)
        if self.current is None:
            self.current = session_id

    def reset(self) -> None:
        """The link went down: nothing it said holds. What was raised stays raised, until a resync shows it gone."""
        self.busy.clear()
        self.pending.clear()

    def resync(self, client: ServerPort) -> list[LinkedEvent]:
        """Blocking. The server's whole state read again (each request with its own timeout), then the current
        session's state as one event."""
        listed = client.request("GET", f"/session?roots=true&limit={SESSIONS_LISTED}") or []
        status = client.request("GET", "/session/status") or {}
        permissions = client.request("GET", "/permission") or []
        questions = client.request("GET", "/question") or []
        self.reset()
        for info in _dicts(listed):  # every pane's and past run's (one database): their parents only, never current
            if isinstance(sid := info.get("id"), str):
                parent = info.get("parentID")
                self.parents[sid] = parent if isinstance(parent, str) else None
        if isinstance(status, dict):
            self.busy = {s for s, v in status.items() if isinstance(v, dict) and v.get("type") in ("busy", "retry")}
        for asked in [*map(_permission, _dicts(permissions)), *map(_question, _dicts(questions))]:
            if asked is not None and asked.event.request_id:
                self.pending[asked.event.request_id] = asked
        self.raised &= set(self.pending)
        self._learn(client, {*self.busy, *(a.session_id for a in self.pending.values())})
        # This server's own status and requests (each OpenCode keeps them in its process): its sessions.
        busy_roots = sorted({self.root_of(s) for s in self.busy})
        self.mine |= {*busy_roots, *(self.root_of(a.session_id) for a in self.pending.values())}
        if self.current not in self.mine:  # none yet, or (a new tracker) not said here: only one at work here
            self.current = busy_roots[0] if len(busy_roots) == 1 else None
        self._show(self.current)
        self.load(client)
        for asked in self.pending.values():
            if self._shown(asked.session_id):
                self._prompt_item(asked)
        return self.snapshot()  # none yet (a TUI that has not started one): idle at its input

    def _prompt_item(self, asked: Asked) -> None:
        event = asked.event
        if self.items is None or event.request_id is None:
            return
        if event.kind == LinkedKind.QUESTION_ASKED:
            text = "\n".join(q.question for q in event.questions) or None
            self._news(self.items.prompt(event.request_id, ConversationItemKind.QUESTION, text, None))
        else:
            self._news(
                self.items.prompt(event.request_id, ConversationItemKind.APPROVAL, event.detail, event.tool_name)
            )

    def _learn(self, client: ServerPort, sessions: set[str]) -> None:
        """Blocking. The parents of sessions not seen yet (subagents: a resync lists roots only), up their chains,
        at most `LEARNED_AT_MOST` lookups."""
        asks = 0
        todo = [s for s in sessions if s not in self.parents]
        while todo and asks < LEARNED_AT_MOST:
            sid = todo.pop()
            if sid in self.parents:
                continue
            asks += 1
            try:
                info = client.request("GET", f"/session/{sid}")
            except NotFound:
                info = None
            parent = info.get("parentID") if isinstance(info, dict) else None
            self.parents[sid] = parent if isinstance(parent, str) else None
            if isinstance(parent, str) and parent not in self.parents:
                todo.append(parent)


def _resolved(kind: str, reply: Any) -> ItemStatus:
    if kind == "permission.replied":
        return ItemStatus.DENIED if reply == "reject" else ItemStatus.ALLOWED
    return ItemStatus.ANSWERED if kind == "question.replied" else ItemStatus.DISMISSED


def _obj(found: Any) -> dict[str, Any]:
    return found if isinstance(found, dict) else {}


def _str(found: Any) -> str | None:
    return found if isinstance(found, str) else None


def _dicts(found: Any) -> Iterable[dict[str, Any]]:
    return [x for x in found if isinstance(x, dict)] if isinstance(found, list) else []


def _permission(p: dict[str, Any]) -> Asked | None:
    request, sid = p.get("id"), p.get("sessionID")
    if not (isinstance(request, str) and isinstance(sid, str)):
        return None
    patterns = [x for x in p.get("patterns") or [] if isinstance(x, str)]
    tool = _str(p.get("permission"))
    detail = truncate(", ".join(patterns)) if patterns else None
    asked = LinkedEvent(
        LinkedKind.PERMISSION_ASKED, request_id=request, tool_name=tool, detail=detail, options=PERMISSION_OPTIONS
    )
    return Asked(sid, asked)


def _question(p: dict[str, Any]) -> Asked | None:
    request, sid = p.get("id"), p.get("sessionID")
    if not (isinstance(request, str) and isinstance(sid, str)):
        return None
    questions = []
    for q in _dicts(p.get("questions")):
        if not isinstance(text := q.get("question"), str):
            continue
        options = [
            QuestionOption(label=o["label"], description=_str(o.get("description")))
            for o in _dicts(q.get("options"))
            if isinstance(o.get("label"), str)
        ]
        header = _str(q.get("header"))
        questions.append(
            PendingQuestion(
                question=text,
                header=header,
                multi_select=bool(q.get("multiple")),
                options=options,
                free_text=q.get("custom") is not False,
            )  # fmt: skip
        )
    return Asked(sid, LinkedEvent(LinkedKind.QUESTION_ASKED, request_id=request, questions=questions))
