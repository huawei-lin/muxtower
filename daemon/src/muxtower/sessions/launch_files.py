"""A session's secrets on their way to its agent: one launch file per launch, in a folder only this user can
enter (0700), the file only readable by this user (0600, created exclusively). The pane's wrapper
(`infra/secret_env.py`) reads it, removes it and execs the agent with the values in its environment.

A file whose wrapper never ran (tmux failed, the pane died first, the daemon stopped mid-launch) would keep a
live token on disk: a launch that fails removes its own, and the sweep at the daemon's start and at each launch
removes any older than `LAUNCH_FILE_MAX_AGE`. A launch's wrapper runs within a few seconds of tmux creating the
pane (`infra/tmux.py`: 3 s for tmux to answer, 1.5 s `started`); a file that old is never read.
"""

import json
import logging
import os
import secrets
import time
from pathlib import Path

logger = logging.getLogger("muxtower.sessions")

LAUNCH_FILE_MAX_AGE = 60.0  # seconds: past every launch's timeout, with room for a loaded machine


WRAPPER = "secret_env.py"  # `infra/secret_env.py`, run by path ahead of the agent's argv


def unwrapped(words: list[str]) -> list[str]:
    """A pane's start command without the launch wrapper ahead of the agent's own (`python … secret_env.py
    <file> -- <argv>`): what the agent was started with."""
    for i, word in enumerate(words[:-2]):
        if os.path.basename(word) == WRAPPER and words[i + 2] == "--":
            return words[i + 3 :]
    return words


class LaunchFiles:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def _ready(self) -> None:
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.folder.chmod(0o700)  # made before by something else, or under a looser umask

    def write(self, session_id: str, values: dict[str, str]) -> Path:
        """Blocking. A new file holding `values`, readable only by this user."""
        self._ready()
        path = self.folder / f"{session_id}.{secrets.token_hex(4)}.json"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(values, file)
        return path

    def remove(self, path: Path) -> None:
        path.unlink(missing_ok=True)

    def sweep(self, now: float | None = None) -> int:
        """Blocking. Removes the files older than `LAUNCH_FILE_MAX_AGE`; how many went."""
        if not self.folder.is_dir():
            return 0
        now = time.time() if now is None else now
        removed = 0
        for path in self.folder.iterdir():
            try:
                if now - path.lstat().st_mtime > LAUNCH_FILE_MAX_AGE:
                    path.unlink()
                    removed += 1
            except FileNotFoundError:
                continue  # its wrapper took it meanwhile
        if removed:
            logger.warning("removed %d launch file(s) no session's start read", removed)
        return removed
