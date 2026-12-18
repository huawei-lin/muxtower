"""The images and videos a session's conversation shows, read for the app (`media_routes.py`). Part of
`SessionDirectory`; a hub reads a node's session's from its node, in pieces (`nodes/media.py`).

A file is read only if the conversation names it (as written: `~/`, or relative to the session's folder, is
resolved on the session's machine), and only on that machine. An image inside a tool's result is read again from
the session's transcript or log, and the last few kept decoded while they are being sent."""

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from muxtower.errors import Conflict, NotFound
from muxtower.sessions.inline_identity import compatible
from muxtower.sessions.media import MediaInfo, decoded, file_info, read_file, where
from muxtower.sessions.models import Conversation, MediaSource, Session

SHOWN_ITEMS = 2000  # the latest items looked through first (a builder keeps fewer: then the transcript, `shows`)
KEPT_INLINE = 2  # decoded inline images kept while pieces of them are asked for
SHOWN_SECONDS = 60.0  # a path found shown is not looked for again for this long (a video is read in many pieces)
KEPT_SHOWN = 64


@dataclass(frozen=True)
class MediaAsk:
    """A file as the conversation wrote it (`path`), or the `index`th image in item `seq`'s tool result."""

    path: str | None = None
    seq: int | None = None
    index: int | None = None
    inline_id: str | None = None

    def params(self) -> dict[str, Any]:
        if self.inline_id is not None:
            return {"seq": self.seq, "index": self.index, "inline_id": self.inline_id}
        return {"path": self.path} if self.path is not None else {"seq": self.seq, "index": self.index}

    @classmethod
    def of(cls, params: dict[str, Any]) -> "MediaAsk":
        if "inline_id" in params:
            if (
                not isinstance(params["inline_id"], str)
                or "path" in params
                or type(params.get("seq")) is not int
                or type(params.get("index")) is not int
            ):
                raise NotFound("invalid inline image reference")
            return cls(seq=int(params["seq"]), index=int(params["index"]), inline_id=params["inline_id"])
        if isinstance(params.get("path"), str):
            return cls(path=params["path"])
        return cls(seq=int(params.get("seq") or 0), index=int(params.get("index") or 0))


class MediaReading:
    home: Path = Path.home()
    _inline_lock: threading.Lock
    _inline_kept: "OrderedDict[tuple[str, MediaAsk], tuple[object, tuple[MediaInfo, bytes]]]"
    _shown: "OrderedDict[tuple[str, str], float]"  # (session, path) → until when it counts as shown

    def _media_init(self) -> None:
        self._inline_lock = threading.Lock()
        self._inline_kept = OrderedDict()
        self._shown = OrderedDict()

    def _shown_earlier(self, session_id: str, written: str) -> bool:
        """Whether an item further back than those kept shows it (its transcript, read whole); False where there is
        none to read."""
        return False

    def get(self, session_id: str) -> Session:
        raise NotImplementedError

    def conversation(self, session_id: str, after: int, limit: int, around: int | None = None) -> Conversation:
        raise NotImplementedError

    def _inline_version(self, session_id: str) -> object:
        return self.get(session_id).id

    def _inline_data(self, session_id: str, seq: int, index: int, inline_id: str | None = None) -> str:
        raise NotImplementedError

    def media_info(self, session_id: str, ask: MediaAsk) -> MediaInfo:
        if ask.path is not None:
            return file_info(self._media_path(session_id, ask.path))
        return self._decoded(session_id, ask)[0]

    def read_media(self, session_id: str, ask: MediaAsk, offset: int, length: int) -> bytes:
        if ask.path is not None:
            return read_file(self._media_path(session_id, ask.path), offset, length)
        return self._decoded(session_id, ask)[1][offset : offset + max(0, length)]

    def _media_path(self, session_id: str, written: str) -> Path:
        session = self.get(session_id)
        if not self._is_shown(session.id, written):
            raise NotFound("the conversation shows no such image or video")
        if not session.on_host:
            raise Conflict("the file is on the machine the session runs on, which is not this one")
        return where(written, self.home, session.working_dir or session.cwd)

    def _is_shown(self, session_id: str, written: str) -> bool:
        """Whether the conversation shows the file: its latest items, else further back. Remembered a minute once
        found, so the pieces of one video do not look again; the file itself is opened and checked for each."""
        key, now = (session_id, written), time.monotonic()
        with self._inline_lock:
            if self._shown.get(key, 0.0) > now:
                self._shown.move_to_end(key)
                return True
        items = self.conversation(session_id, 0, SHOWN_ITEMS).items
        found = any(m.source == MediaSource.FILE and m.path == written for item in items for m in item.media)
        if not found and not self._shown_earlier(session_id, written):
            return False
        with self._inline_lock:
            self._shown[key] = now + SHOWN_SECONDS
            self._shown.move_to_end(key)
            while len(self._shown) > KEPT_SHOWN:
                self._shown.popitem(last=False)
        return True

    def _decoded(self, session_id: str, ask: MediaAsk) -> tuple[MediaInfo, bytes]:
        version = self._inline_version(session_id)
        key = (session_id, ask)
        cache = self._inline_kept
        with self._inline_lock:
            if (kept := cache.pop(key, None)) is not None and compatible(kept[0], version, ask.inline_id):
                cache[key] = version, kept[1]
                return kept[1]
        found = decoded(self._inline_data(session_id, ask.seq or 0, ask.index or 0, ask.inline_id))
        current = self._inline_version(session_id)
        if not compatible(version, current, ask.inline_id):
            raise NotFound("the transcript changed")
        with self._inline_lock:
            cache[key] = current, found
            while len(cache) > KEPT_INLINE:
                cache.popitem(last=False)
        return found
