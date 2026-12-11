"""Local files linked from a session's conversation, read for the app (`file_routes.py`). Part of
`SessionDirectory`; a hub reads a node's session's files from its node in pieces (`nodes/file.py`).

A file is read only if a conversation item links it (as normalized by `local_link_path`: `file:///`, `~/`,
or relative to the session's working folder, resolved on the session's machine), and only on that machine."""

import threading
import time
from collections import OrderedDict
from pathlib import Path

from muxtower.errors import Conflict, NotFound
from muxtower.sessions.files import (
    SessionFileInfo,
    linked_files,
    local_link_path,
    read_session_file_bytes,
    session_file_info,
)
from muxtower.sessions.media import where
from muxtower.sessions.models import Conversation, ConversationItem, ConversationItemKind, Session

LINKED_ITEMS = 2000
LINKED_SECONDS = 60.0
KEPT_LINKED = 64
LINKED_KINDS = frozenset({ConversationItemKind.REPLY, ConversationItemKind.PROMPT, ConversationItemKind.TOOL})


def item_linked_files(item: ConversationItem) -> list[str]:
    """Local file paths linked by a conversation item (reply/prompt/tool text or thinking)."""
    if item.kind not in LINKED_KINDS:
        return []
    found = linked_files(item.text)
    if item.thinking:
        for path in linked_files(item.thinking):
            if path not in found:
                found.append(path)
    return found


class FileReading:
    home: Path = Path.home()
    _linked_files_lock: threading.Lock
    _linked_files: "OrderedDict[tuple[str, str], float]"  # (session, normalized path) -> until when it counts as linked

    def _file_init(self) -> None:
        self._linked_files_lock = threading.Lock()
        self._linked_files = OrderedDict()

    def _linked_earlier(self, session_id: str, target: str) -> bool:
        """Whether an item further back than those kept links `target` (its transcript, read whole)."""
        return False

    def get(self, session_id: str) -> Session:
        raise NotImplementedError

    def conversation(self, session_id: str, after: int, limit: int, around: int | None = None) -> Conversation:
        raise NotImplementedError

    def file_info(self, session_id: str, path: str) -> SessionFileInfo:
        return session_file_info(self._linked_file_path(session_id, path))

    def read_session_file(self, session_id: str, path: str, offset: int, length: int) -> bytes:
        return read_session_file_bytes(self._linked_file_path(session_id, path), offset, length)

    def _linked_file_path(self, session_id: str, written: str) -> Path:
        target = local_link_path(written)
        if target is None:
            raise NotFound("the conversation links no such file")
        session = self.get(session_id)
        if not self._is_linked(session.id, target):
            raise NotFound("the conversation links no such file")
        if not session.on_host:
            raise Conflict("the file is on the machine the session runs on, which is not this one")
        return where(target, self.home, session.working_dir or session.cwd)

    def _is_linked(self, session_id: str, target: str) -> bool:
        key, now = (session_id, target), time.monotonic()
        with self._linked_files_lock:
            if self._linked_files.get(key, 0.0) > now:
                self._linked_files.move_to_end(key)
                return True
        items = self.conversation(session_id, 0, LINKED_ITEMS).items
        found = any(target in item_linked_files(item) for item in items)
        if not found and not self._linked_earlier(session_id, target):
            return False
        with self._linked_files_lock:
            self._linked_files[key] = now + LINKED_SECONDS
            self._linked_files.move_to_end(key)
            while len(self._linked_files) > KEPT_LINKED:
                self._linked_files.popitem(last=False)
        return True
