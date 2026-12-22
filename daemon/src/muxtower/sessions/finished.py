"""Whether a watched session finished a turn since its watcher was last told, for both that tell one: the concierge
(`concierge/service.py`) and `watch_session` (`sessions/watches.py`).

A turn is told on evidence of the turn, never because the reply reads differently: one reply has two texts (a hook's,
cut, and the Remote Control log's), a log lags, and after a restart a reply is missing until its source is read. The
evidence is a turn end (a Stop, or a linked server's) other than the one told, or a reply in the log past those told.
Only a session with neither a log nor a turn end goes by its text alone. With no evidence nothing is told and nothing
is marked told: it is looked at again.

An item's seq counts in one log only (a transcript, a Remote Control session), so what is kept names its log; in
another one it starts again, silently unless that log holds a reply written since. One log can also be numbered again
(`Conversation.numbering`): the place told up to is then found by when its replies were written, or, where they carry no
time, by the replies themselves."""

import hashlib
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from muxtower.agent_text import truncate
from muxtower.errors import Conflict, NotFound, Unavailable
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.failures import episode
from muxtower.sessions.models import Conversation, ConversationItem, ConversationItemKind, Session

PAGE = 50  # items read at once
ALL = 2000  # as many as any source keeps: to find the place told up to in a log numbered again
UNFINISHED = (AgentState.BUSY, *APPROVABLE_STATES)  # at work, or its turn waits on a dialog


def digest(text: str | None) -> str | None:
    """The same for a reply and for its text as a hook cuts it; None for no reply, which says nothing."""
    text = truncate((text or "").strip())
    return hashlib.sha256(text.encode()).hexdigest()[:16] if text else None


@dataclass
class Told:
    """What a watcher was last told of a session, kept as JSON by the concierge."""

    reply: str | None = None  # the reply's digest
    ended: float | None = None  # the turn end it came with (`SessionDirectory.replied`)
    at: float | None = None  # when it was written: another log's replies up to then are not news
    log: str | None = None  # the log `seq` and `checked` count in
    seq: int = 0  # its replies up to here are told
    checked: int = 0  # its replies up to here were looked at, told or not (an interrupted turn's are not)
    checked_at: float | None = None  # when the last of those was written
    last: str | None = None  # the digest of the reply at `seq`: the told one's place, while that one is awaited
    awaited: bool = False  # the log did not hold the told reply yet: it is not news when it comes
    cursor_log: str | None = None  # the log the watcher's cursor counts in
    failed: str | None = None  # the failure told, until a turn ends well (`failures.episode`)

    def dump(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def load(cls, data: object) -> "Told | None":
        """None for what this version does not read."""
        if not isinstance(data, dict):
            return None
        try:
            return cls(
                reply=_text(data["reply"]), ended=_number(data["ended"]), at=_number(data["at"]),
                log=_text(data["log"]), seq=int(data["seq"]), checked=int(data["checked"]),
                checked_at=_number(data["checked_at"]), last=_text(data["last"]),
                awaited=bool(data["awaited"]), cursor_log=_text(data["cursor_log"]),
                failed=_text(data.get("failed")),
            )  # fmt: skip
        except (KeyError, TypeError, ValueError, OverflowError):
            return None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _number(value: Any) -> float | None:
    return None if value is None else float(value)


@dataclass
class Mark:
    """What a watcher knows of one session."""

    state: str | None = None  # its last state that was known
    cursor: int | None = None  # the conversation item it was told up to
    told: Told = field(default_factory=Told)
    looked: tuple[object, ...] | None = None  # what the last look that settled went by: the same, not read again
    held: bool = False  # a reply is there with no evidence of its turn yet: looked at again


@dataclass(frozen=True)
class News:
    kind: str  # needs_owner | failed | finished
    after: int | None  # the cursor before it; None in another log
    latest: int | None
    said: str | None = None


@dataclass(frozen=True)
class _Reply:
    seq: int
    at: float | None
    digest: str | None
    text: str | None


@dataclass(frozen=True)
class _Log:
    id: str
    latest: int
    replies: list[_Reply]


def _written(at: datetime | None) -> float | None:
    if at is None:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).timestamp()


def _log_id(session: Session, read: Conversation) -> str:
    base = f"thread:{read.thread}" if read.thread else f"source:{session.remote_id or session.id}"
    return f"{base}#{read.numbering or ''}"


def _renumbered(told: Told, log: str) -> bool:
    """The log told from, its items numbered again since."""
    return told.log is not None and told.log != log and told.log.rpartition("#")[0] == log.rpartition("#")[0]


class Turns:
    def __init__(self, directory: SessionDirectory, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.directory = directory
        self.clock = clock
        self.started = clock().timestamp()  # replies written before it, and not looked at, came while it was down

    # --- reading ------------------------------------------------------------------------------

    def _read(self, session: Session, after: int, limit: int) -> Conversation | None:
        if not session.capabilities.conversation:
            return None
        try:
            return self.directory.conversation(session.id, after, limit)
        except (Conflict, NotFound, Unavailable, OSError):
            return None

    def _log(self, session: Session, told: Told) -> _Log | None:
        """Its latest items, and in the log told from every one past those told."""
        read = self._read(session, 0, PAGE)
        if read is None:
            return None
        if len(read.items) == PAGE and _renumbered(told, _log_id(session, read)):
            read = self._read(session, 0, ALL)
            if read is None:
                return None
        log, items = _log_id(session, read), {i.seq: i for i in read.items}
        if not read.items and _renumbered(told, log):
            return None  # not read back yet after the restart
        after = told.seq
        while log == told.log and len(read.items) == PAGE and after < min(items) - 1:
            more = self._read(session, after, PAGE)
            if more is None or _log_id(session, more) != log:
                return None  # it moved meanwhile: next time
            before = min(items)
            items.update((i.seq, i) for i in more.items)
            if not more.items or more.items[-1].seq >= before:
                break
            after = more.items[-1].seq
        return _Log(log, read.latest_seq, [_reply(items[s]) for s in sorted(items) if _is_reply(items[s])])

    # --- what is new --------------------------------------------------------------------------

    def baseline(self, session: Session) -> Mark:
        """Told from here on: nothing it said until now is news."""
        mark = Mark(state=session.state.value)
        turn = self.directory.replied(session.id)
        log = self._log(session, mark.told)
        self._tell(mark, log, session.last_message, turn[1] if turn else None)
        mark.told.at = self.clock().timestamp()
        if log is not None and log.replies and log.replies[-1].digest == mark.told.reply:
            mark.told.awaited = False  # it is there already: the next with that text is another turn's
            # Its machine's clock can be ahead of this one's: not newer than itself.
            mark.told.at = max(mark.told.at, log.replies[-1].at or 0)
        mark.told.failed = episode(session)
        self._moved(mark, "", (log.id, log.latest) if log else None)
        return mark

    def news(self, session: Session, mark: Mark) -> News | None:
        """Blocking. What to tell of it, marked told; None when nothing, or nothing that is sure yet."""
        mark.held = False
        if session.state == AgentState.UNKNOWN:  # not read yet, or interrupted: it says nothing
            return None
        before, mark.state = mark.state, session.state.value
        if (failed := episode(session)) is not None:
            turn = self.directory.replied(session.id)
            known, said_last = failed == mark.told.failed, (digest(session.last_message), turn[1] if turn else None)
            if known and said_last == (mark.told.reply, mark.told.ended):
                return None
            # What it said in that turn, now or later, is told with the failure: no finished turn once it is over.
            log = self._log(session, mark.told)
            self._tell(mark, log, session.last_message, said_last[1])
            mark.told.failed = failed
            if known:
                return None
            return self._moved(mark, "failed", (log.id, log.latest) if log else None)
        if session.needs_attention and before != mark.state:
            read = self._read(session, 0, 1)
            return self._moved(mark, "needs_owner", (_log_id(session, read), read.latest_seq) if read else None)
        reply = digest(session.last_message)
        if session.state in UNFINISHED or reply is None:
            return None
        turn = self.directory.replied(session.id)
        if turn is not None and digest(turn[0]) != reply:  # it ended after `session` was read: next time, whole
            mark.held = True
            return None
        ended = turn[1] if turn else None
        going_by = (mark.state, reply, ended, session.output_at, session.updated_at, session.remote_id)
        if going_by == mark.looked:
            return None
        log = self._log(session, mark.told)
        text = self._finished(session, mark.told, log, reply, ended)
        if text is not None:
            self._tell(mark, log, text, ended)
            mark.told.failed = None
            mark.looked = going_by
            return self._moved(mark, "finished", (log.id, log.latest) if log else None, text)
        # A reply whose turn end was told is waited for no more: the log told of a later one.
        waited = reply != mark.told.reply and (ended is None or ended != mark.told.ended)
        mark.held = waited or (log is None and mark.told.log is not None)
        mark.looked = None if mark.held else going_by
        return None

    def _finished(self, session: Session, told: Told, log: _Log | None, reply: str, ended: float | None) -> str | None:
        """What it said in a turn that ended since; None without evidence of one."""
        text = session.last_message
        new = _new(told, log) if log else []
        if ended is not None and ended != told.ended:
            return text
        if log is None:
            return text if ended is None and told.log is None and reply != told.reply else None
        same = log.id == told.log or _renumbered(told, log.id)
        if not same:
            # The reply told is in both logs, written at about the same time.
            new = [r for r in new if r.digest != told.reply]
        if any(r.digest == reply for r in new):
            return text
        # Another text can be a new reply the log words otherwise; not one whose turn end was told, or the log's own
        # from before.
        if new and reply != told.reply and ended is None and all(r.digest != reply for r in log.replies):
            return text
        if same and new and self._missed(told, log, new[-1]):
            return new[-1].text  # a turn that ended with the daemon down: no hook told of its reply
        self._settle(told, log, reply)
        return None

    def _missed(self, told: Told, log: _Log, newest: _Reply) -> bool:
        """Written before the daemon started, and never looked at."""
        if newest.at is None or newest.at >= self.started:
            return False
        if log.id == told.log:
            return newest.seq > told.checked
        return told.checked_at is None or newest.at > told.checked_at

    def _settle(self, told: Told, log: _Log, reply: str) -> None:
        """Nothing new in it: what is known of the log, kept."""
        newest = log.replies[-1] if log.replies else None
        if log.id != told.log:
            absent = told.reply is not None and all(r.digest != told.reply for r in log.replies)
            # Numbered again, the log can start after the reply told: that one does not come any more.
            told.awaited = absent and (told.awaited or not _renumbered(told, log.id))
            if told.at is None:  # told by a version that kept no log: from here on
                told.at, told.reply, told.awaited = self.clock().timestamp(), reply, False
            told.log, told.seq, told.last = log.id, *_end(newest)
        elif told.awaited and (came := _awaited(told, log)) is not None:
            told.seq, told.last, told.awaited = came, told.reply, False
        told.checked, told.checked_at = _end(newest)[0], newest.at if newest else None

    def _tell(self, mark: Mark, log: _Log | None, said: str | None, ended: float | None) -> None:
        told, reply = mark.told, digest(said)
        new = _new(told, log) if log else []
        found = next((r for r in reversed(new) if r.digest == reply), None)
        now = self.clock().timestamp()
        if ended is not None and ended != told.ended:
            told.at = ended
        else:
            told.at = found.at if found and found.at else now
        told.reply, told.awaited = reply, reply is not None and found is None
        told.ended = told.ended if ended is None else ended
        if log is not None:
            told.log = log.id
            newest = log.replies[-1] if log.replies else None
            told.seq, told.last = _end(newest)
            told.checked, told.checked_at = told.seq, newest.at if newest else None

    def _moved(self, mark: Mark, kind: str, to: tuple[str, int] | None, said: str | None = None) -> News:
        """The news, and its cursor moved: never back in a log, and from another one's end in that one."""
        if to is None:
            return News(kind, mark.cursor, None, said)
        log, latest = to
        after = mark.cursor if log == mark.told.cursor_log else None
        mark.cursor, mark.told.cursor_log = max(latest, after or 0), log
        return News(kind, after, latest, said)


def said(session: Session, news: News) -> str | None:
    """What a finished turn's event quotes: the summary of its reply, once made, else the reply."""
    summary = session.reply_summary if digest(news.said) == digest(session.last_message) else None
    return summary or news.said


def _is_reply(item: ConversationItem) -> bool:
    return item.kind == ConversationItemKind.REPLY


def _reply(item: ConversationItem) -> _Reply:
    return _Reply(item.seq, _written(item.at), digest(item.text), item.text)


def _end(newest: _Reply | None) -> tuple[int, str | None]:
    return (newest.seq, newest.digest) if newest else (0, None)


def _awaited(told: Told, log: _Log) -> int | None:
    return next((r.seq for r in log.replies if r.seq > told.seq and r.digest == told.reply), None)


def _new(told: Told, log: _Log) -> list[_Reply]:
    """The log's replies that are not of a turn told, by their place in the log told from, else by their time."""
    if _renumbered(told, log.id) and any(r.at is None for r in log.replies):
        return _after_told(told, log.replies)
    since = [r for r in log.replies if told.at is not None and r.at is not None and r.at > told.at]
    if log.id != told.log:
        return since
    past = [r for r in log.replies if r.seq > told.seq]
    if not told.awaited:
        return past
    if (came := _awaited(told, log)) is not None:
        return [r for r in past if r.seq > came]
    return [r for r in past if r in since]


def _after_told(told: Told, replies: list[_Reply]) -> list[_Reply]:
    """Those after the last that reads as the one told; none when it cannot be found: never one told twice."""
    if told.reply is None and told.last is None:
        return replies  # it had said nothing
    for known in (told.reply, told.last):
        places = [n for n, r in enumerate(replies) if known is not None and r.digest == known]
        if places:
            return replies[places[-1] + 1 :]
    return []
