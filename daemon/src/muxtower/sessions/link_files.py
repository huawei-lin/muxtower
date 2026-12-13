"""Where a linked pane's server (`sources/linked.py`) is, and its password: `<state>/links/<session id>.json`
({port, password}), the folder only this user can enter (0700), each file only this user can read (0600). Kept
while its session lives, and while it is interrupted (to link again when it is started again); removed when it is
archived or gone, and by the sweep at the daemon's start. A file that is not this user's own regular file,
readable by no one else, holding a port and a password, is not trusted: read as none, its contents never logged."""

import json
import logging
import os
import re
import secrets
import stat
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger("muxtower.linked")
SESSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")


@dataclass(frozen=True)
class LinkFile:
    port: int
    password: str = field(repr=False)


class LinkFiles:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def _path(self, session_id: str) -> Path:
        if not SESSION_ID.fullmatch(session_id):
            raise ValueError("not a session id")
        return self.folder / f"{session_id}.json"

    def save(self, session_id: str, port: int, password: str) -> None:
        """Blocking. Its server's port and password, replacing any (written whole, never half)."""
        path = self._path(session_id)
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.folder.chmod(0o700)
        temporary = self.folder / f".{session_id}.{secrets.token_hex(4)}.tmp"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump({"port": port, "password": password}, file)
            os.replace(temporary, path)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise

    def load(self, session_id: str) -> LinkFile | None:
        """Blocking. Its server's port and password, if a trusted file says them."""
        try:
            fd = os.open(self._path(session_id), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)  # a FIFO: no wait
        except (OSError, ValueError):
            return None
        with os.fdopen(fd, encoding="utf-8") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                logger.warning("session %s: its link file is not this user's own private file: not linked", session_id)
                return None
            try:
                found = json.load(file)
            except ValueError:
                found = None
        port, password = (found.get("port"), found.get("password")) if isinstance(found, dict) else (None, None)
        if not (isinstance(port, int) and 0 < port < 65536 and isinstance(password, str) and password):
            logger.warning("session %s: its link file cannot be read: not linked", session_id)
            return None
        return LinkFile(port, password)

    def remove(self, session_id: str) -> None:
        try:
            self._path(session_id).unlink(missing_ok=True)
        except ValueError:
            return

    def sweep(self, keep: Collection[str]) -> int:
        """Blocking. Removes the files of sessions not in `keep` (neither live nor interrupted), and any half-written
        one; how many went."""
        if not self.folder.is_dir():
            return 0
        removed = 0
        for path in self.folder.iterdir():
            if not (path.name.endswith(".tmp") or (path.suffix == ".json" and path.stem not in keep)):
                continue
            try:
                if not stat.S_ISREG(path.lstat().st_mode):
                    logger.warning("left %s in the links folder: not a regular file", path.name)
                    continue
                path.unlink()
                removed += 1
            except OSError:  # gone meanwhile, or not ours to remove: never a reason to stop
                continue
        if removed:
            logger.info("removed %d link file(s) of sessions that are gone", removed)
        return removed
