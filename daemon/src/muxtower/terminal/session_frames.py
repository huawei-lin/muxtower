"""The session list of `/v1/stream` as text, made once per list for every connection: a hub with hundreds of archived
sessions would send megabytes of it at every change. Every device sees the same list, so nothing of a connection goes
into it. Called from worker threads, a session at a time: one call for the whole list would hold the interpreter, and
with it the event loop, for all of it.

A client that asks for `changes` gets the whole list once, then what differs from the one it was sent last, whichever
that is: a `Snapshot` it holds. A snapshot's `seq` names it and orders nothing: lists are read before they are numbered
here, so a higher number is not always a newer list."""

import json
import threading
from collections.abc import Sequence
from dataclasses import dataclass

from muxtower.sessions.models import Session

WHOLE_SHARE = 0.5  # changes larger than this share of the whole list: the whole list instead


@dataclass(frozen=True, eq=False)
class Snapshot:
    """One list: references only, an archived session's text being the same object in all of them."""

    seq: int
    ids: tuple[str, ...]
    texts: tuple[str, ...]

    def same(self, other: "Snapshot") -> bool:
        """To the byte, whatever their numbers."""
        return self is other or (self.ids == other.ids and self.texts == other.texts)


class SessionFrames:
    def __init__(self) -> None:
        self._lock = threading.Lock()  # one frame made at a time: who waits for it takes its texts
        # Each archived session's text, while the list gives the same object (one listed is never changed in place).
        self._archived: dict[str, tuple[Session, str]] = {}
        self._latest: tuple[Sequence[Session], Snapshot] | None = None
        self._whole: tuple[Snapshot, str] | None = None  # the latest list joined, once a client needed it whole
        self._changes: dict[int, str | None] = {}  # by the base's number: what makes the latest list from it

    def snapshot(self, sessions: Sequence[Session]) -> Snapshot:
        """Blocking. The latest one again when the list is equal to it."""
        with self._lock:
            latest = self._latest
            if (
                latest is not None
                and len(latest[0]) == len(sessions)
                and all(a is b for a, b in zip(latest[0], sessions, strict=True))
            ):
                return latest[1]
            archived: dict[str, tuple[Session, str]] = {}
            texts = []
            for s in sessions:
                if s.archived_at is None:
                    texts.append(s.model_dump_json())
                    continue
                kept = self._archived.get(s.id)
                if kept is None or kept[0] is not s:
                    kept = (s, s.model_dump_json())
                archived[s.id] = kept
                texts.append(kept[1])
            made = Snapshot(latest[1].seq + 1 if latest else 1, tuple(s.id for s in sessions), tuple(texts))
            if latest is not None and made.same(latest[1]):
                made = latest[1]
            else:
                self._whole, self._changes = None, {}
            self._archived, self._latest = archived, (list(sessions), made)
            return made

    def whole(self, snapshot: Snapshot, numbered: bool = False) -> str:
        """Blocking. As `SessionsFrame`; its `seq` only for a client that takes changes: another gets the frame as it
        was before there were any."""
        with self._lock:
            if self._whole is not None and self._whole[0] is snapshot:
                body = self._whole[1]
            else:
                body = '{"type":"sessions","sessions":[' + ",".join(snapshot.texts) + "]"
                if self._latest is not None and self._latest[1] is snapshot:
                    self._whole = (snapshot, body)
        return f'{body},"seq":{snapshot.seq}}}' if numbered else body + "}"

    def changes(self, base: Snapshot, snapshot: Snapshot) -> str:
        """Blocking. As `SessionsChangesFrame`: what makes `snapshot` of `base`; the whole list, numbered, where that
        is about as large."""
        with self._lock:
            latest = self._latest is not None and self._latest[1] is snapshot
            if latest and base.seq in self._changes:
                text = self._changes[base.seq]
            else:
                text = _changes(base, snapshot)
                if latest:
                    self._changes[base.seq] = text
        return self.whole(snapshot, numbered=True) if text is None else text


def _changes(base: Snapshot, new: Snapshot) -> str | None:
    """None: the whole list is the better thing to send."""
    was, now = dict(zip(base.ids, base.texts, strict=True)), dict(zip(new.ids, new.texts, strict=True))
    if len(was) != len(base.ids) or len(now) != len(new.ids):
        return None  # an id twice: which one changed could not be told
    changed = [text for sid, text in now.items() if was.get(sid) != text]
    removed = [sid for sid in base.ids if sid not in now]
    # The order a client makes by itself: the ones it has where they are, then the new ones.
    order = [sid for sid in base.ids if sid in now] + [sid for sid in new.ids if sid not in was]
    text = (
        f'{{"type":"sessions_changes","base":{base.seq},"seq":{new.seq},"changed":[{",".join(changed)}],'
        f'"removed":{_ids(removed)},"order":{"null" if tuple(order) == new.ids else _ids(new.ids)}}}'
    )
    whole = sum(map(len, new.texts)) + len(new.texts)
    return None if (changed or removed) and len(text) > whole * WHOLE_SHARE else text


def _ids(ids: Sequence[str]) -> str:
    return json.dumps(ids, separators=(",", ":"), ensure_ascii=False)
