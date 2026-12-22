"""The `sessions` frame of `/v1/stream` as text, made once per list for every connection: a hub with hundreds of
archived sessions sends megabytes of it at every change. Every device sees the same list, so nothing of a connection
goes into it. Called from worker threads, a session at a time: one call for the whole list would hold the interpreter,
and with it the event loop, for all of it."""

import threading
from collections.abc import Sequence

from muxtower.sessions.models import Session

HEAD, TAIL = '{"type":"sessions","sessions":[', "]}"


class SessionFrames:
    def __init__(self) -> None:
        self._lock = threading.Lock()  # one frame made at a time: who waits for it takes its texts
        # Each archived session's text, while the list gives the same object (one listed is never changed in place).
        self._archived: dict[str, tuple[Session, str]] = {}
        self._latest: tuple[Sequence[Session], str] | None = None

    def text(self, sessions: Sequence[Session]) -> str:
        """Blocking. As `SessionsFrame(sessions=sessions).model_dump_json()`."""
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
            made = HEAD + ",".join(texts) + TAIL
            self._archived, self._latest = archived, (list(sessions), made)
            return made
