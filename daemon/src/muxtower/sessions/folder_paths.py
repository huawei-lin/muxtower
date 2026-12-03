"""Choose folder spellings on the machine that owns the filesystem."""

import os
import threading
import time
from pathlib import Path

from muxtower.sessions.models import GitPlace, Session
from muxtower.teams.checkout import CACHE_SECONDS


def _below(path: str, parent: str) -> str | None:
    if path == parent:
        return ""
    prefix = parent.rstrip("/") + "/"
    return path[len(prefix) :] if path.startswith(prefix) else None


class FolderPaths:
    """Cache resolution per path. A slow mount can occupy one worker without holding up listings."""

    def __init__(self, home: str | None = None) -> None:
        self.home = home or os.path.expanduser("~")
        self._worker = threading.Lock()
        self._known: dict[str, tuple[float, str]] = {}
        self._aliases: dict[str, str] = {}  # logical link → resolved target
        self._observed: set[str] = set()
        self._home_checked = float("-inf")

    def _read(self, path: str, ready: threading.Event) -> None:
        try:
            now = time.monotonic()
            if now - self._home_checked > CACHE_SECONDS:
                self._home_checked = now
                self._read_home()
                for alias in tuple(self._aliases):
                    target = os.path.realpath(alias)
                    if target != alias and os.path.isdir(target):
                        self._aliases[alias] = target
                    else:
                        self._aliases.pop(alias, None)
                        self._observed.discard(alias)
            real_parent = "/"
            for part in reversed((Path(path), *Path(path).parents)):
                logical = str(part)
                real = os.path.realpath(part)
                if logical != real and os.path.join(real_parent, part.name) != real and part.is_symlink():
                    self._aliases[logical] = real
                    self._observed.add(logical)
                elif logical in self._aliases:
                    self._aliases.pop(logical)
                    self._observed.discard(logical)
                real_parent = real
                self._known[logical] = (now, real)
        except OSError:
            pass
        finally:
            self._worker.release()
            ready.set()

    def _read_home(self) -> None:
        home = Path(self.home)
        try:
            links = [home, *sorted(home.iterdir())]
        except OSError:
            return
        for link in links:
            if link == home or link.is_symlink():
                target = os.path.realpath(link)
                if target != str(link) and os.path.isdir(target):
                    self._aliases.setdefault(str(link), target)

    def spell(self, path: str) -> str:
        if path == "~" or path.startswith("~/"):
            path = self.home + path[1:]
        if path.startswith("/"):
            path = path.rstrip("/") or "/"
        if not os.path.isabs(path):
            return path
        known = self._known.get(path)
        if (known is None or time.monotonic() - known[0] > CACHE_SECONDS) and self._worker.acquire(blocking=False):
            ready = threading.Event()
            threading.Thread(target=self._read, args=(path, ready), daemon=True).start()
            ready.wait(0.05)
            known = self._known.get(path)
        real = known[1] if known else path
        # Prefer a link a session used. Among equivalent links, keep the first one seen.
        matching = (
            (alias, target, suffix)
            for alias, target in self._aliases.copy().items()
            if (suffix := _below(real, target)) is not None
        )
        preferred = min(
            matching,
            key=lambda item: (item[0] not in self._observed, -len(item[1]), _below(item[0], self.home) is None),
            default=None,
        )
        if preferred:
            alias, _, suffix = preferred
            return os.path.join(alias, suffix) if suffix else alias
        return real

    def git(self, place: GitPlace) -> GitPlace:
        return place.model_copy(update={"repo": self.spell(place.repo), "worktree": self.spell(place.worktree)})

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
