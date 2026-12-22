"""Choose folder spellings on the machine that owns the filesystem."""

import logging
import os
import threading
import time
from collections.abc import Iterable
from pathlib import Path

from muxtower.sessions.models import GitPlace, Session
from muxtower.teams.checkout import CACHE_SECONDS

logger = logging.getLogger(__name__)


def _below(path: str, parent: str) -> str | None:
    if path == parent:
        return ""
    prefix = parent.rstrip("/") + "/"
    return path[len(prefix) :] if path.startswith(prefix) else None


class FolderPaths:
    """Cache resolution per path. A slow mount can occupy one worker without holding up listings."""

    def __init__(self, home: str | None = None) -> None:
        self.home = home or os.path.expanduser("~")
        self._lock = threading.Lock()
        self._pending: dict[str | None, threading.Event] = {}
        self._known: dict[str, tuple[float, str]] = {}
        self._aliases: dict[str, str] = {}  # logical link → resolved target
        self._home_checked = float("-inf")

    def _enqueue(self, path: str | None) -> threading.Event | None:
        """Called under the lock. None queues a home scan ahead of paths that need it."""
        if (ready := self._pending.get(path)) is None:
            ready = threading.Event()
            if not self._pending:
                try:
                    # The worker waits for this lock, so it cannot see the queue before we add the entry.
                    threading.Thread(target=self._drain, daemon=True).start()
                except RuntimeError:
                    logger.warning("Could not start the folder lookup worker")
                    logger.debug("Folder lookup worker startup failed", exc_info=True)
                    return None
            self._pending[path] = ready
        return ready

    def warm_home(self) -> None:
        with self._lock:
            self._queue_home()

    def _queue_home(self) -> bool:
        if time.monotonic() - self._home_checked <= CACHE_SECONDS:
            return True
        return self._enqueue(None) is not None

    def _drain(self) -> None:
        while True:
            with self._lock:
                if not self._pending:
                    return
                path = next(iter(self._pending))
            try:
                if path is None:
                    self._read_home()
                else:
                    self._read_path(path)
            except Exception:  # noqa: BLE001 - a failed lookup must leave the worker draining the queue
                logger.warning("Folder lookup failed")
                logger.debug("Folder lookup failure details", exc_info=True)
            finally:
                with self._lock:
                    if path is None:
                        self._home_checked = time.monotonic()
                    self._pending.pop(path).set()

    def _read_path(self, path: str) -> None:
        real_parent = "/"
        resolved = {}
        links = {}
        for part in reversed((Path(path), *Path(path).parents)):
            logical = str(part)
            real = os.path.realpath(part)
            links[logical] = (
                real if logical != real and os.path.join(real_parent, part.name) != real and part.is_symlink() else None
            )
            resolved[logical] = real
            real_parent = real
        now = time.monotonic()
        with self._lock:
            for logical, real in resolved.items():
                self._known[logical] = (now, real)
                if target := links[logical]:
                    self._aliases[logical] = target
                else:
                    self._aliases.pop(logical, None)

    def _read_home(self) -> None:
        self._read_path(self.home)
        links = {}
        for link in Path(self.home).iterdir():
            if link.is_symlink():
                target = os.path.realpath(link)
                if target != str(link) and os.path.isdir(target):
                    links[str(link)] = target
        with self._lock:
            self._aliases = {
                link: target for link, target in self._aliases.items() if os.path.dirname(link) != self.home
            }
            self._aliases.update(links)

    def absolute(self, path: str) -> str:
        if path == "~" or path.startswith("~/"):
            path = self.home + path[1:]
        if path.startswith("/"):
            path = path.rstrip("/") or "/"
        return path

    def resolve(self, path: str) -> str:
        if not os.path.isabs(path):
            return path
        with self._lock:
            known = self._known.get(path)
            home_queued = self._queue_home()
            if known and time.monotonic() - known[0] <= CACHE_SECONDS:
                return known[1]
            if not home_queued:
                return known[1] if known else path
            wait = not known and all(queued is None for queued in self._pending)
            ready = self._enqueue(path)
        if known:
            return known[1]
        if ready is None:
            return path
        if wait:
            ready.wait(0.05)
        with self._lock:
            fresh = self._known.get(path)
        return fresh[1] if fresh else path

    def choose(self, cwds: Iterable[str]) -> "FolderSpelling":
        """Choose aliases for a whole listing from its own cwd spellings."""
        working = {self.absolute(cwd) for cwd in cwds if cwd}
        physical = {cwd for cwd in sorted(working) if self.resolve(cwd) == cwd}
        real_home = self.resolve(self.home)
        aliases = []
        with self._lock:
            known_aliases = self._aliases.copy()
        for link, target in known_aliases.items():
            if link == self.home:
                continue
            in_home = _below(link, self.home) is not None
            used = any(_below(cwd, link) is not None for cwd in working)
            if in_home and (used or os.path.dirname(link) == self.home):
                aliases.append((link, target, used))
            elif used and not any(_below(cwd, target) is not None for cwd in physical):
                aliases.append((link, target, used))
        aliases.sort(key=lambda link: (_below(link[0], self.home) is None, not link[2], -len(link[1]), link[0]))
        return FolderSpelling(self, real_home, [(link, target) for link, target, _ in aliases])


class FolderSpelling:
    def __init__(self, paths: FolderPaths, real_home: str, aliases: list[tuple[str, str]]) -> None:
        self.paths = paths
        self.real_home = real_home
        self.aliases = aliases

    def spell(self, path: str) -> str:
        real = self.paths.resolve(self.paths.absolute(path))
        if _below(real, self.paths.home) is not None:
            return real
        if (suffix := _below(real, self.real_home)) is not None:
            return os.path.join(self.paths.home, suffix) if suffix else self.paths.home
        for link, target in self.aliases:
            if (suffix := _below(real, target)) is not None:
                return os.path.join(link, suffix) if suffix else link
        return real

    def git(self, place: GitPlace) -> GitPlace:
        return place.model_copy(update={"repo": self.spell(place.repo), "worktree": self.spell(place.worktree)})

    def of(self, session: Session, spelled: dict[str, str]) -> tuple[str | None, ...]:
        """Every folder `session()` spells, as it spells them now: with the session itself, all its result depends
        on. `spelled`: each folder's spelling, looked up once for a whole listing."""

        def once(path: str) -> str:
            if path not in spelled:
                spelled[path] = self.spell(path)
            return spelled[path]

        return (
            once(session.cwd),
            *((once(session.git.repo), once(session.git.worktree)) if session.git else (None, None)),
            once(session.project_anchor) if session.project_anchor else None,
            *(once(w.worktree) for w in session.also_writing),
        )

    def session(self, session: Session) -> Session:
        folder = self.spell(session.cwd)
        return session.model_copy(
            update={
                "folder_cwd": folder if folder != session.cwd else None,
                "git": self.git(session.git) if session.git else None,
                "project_anchor": self.spell(session.project_anchor) if session.project_anchor else None,
                "also_writing": [
                    w.model_copy(update={"worktree": self.spell(w.worktree)}) for w in session.also_writing
                ],
            }
        )
