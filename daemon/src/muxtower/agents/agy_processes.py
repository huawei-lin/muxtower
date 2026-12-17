"""Recover a public conversation only from the agent's own open presence lock."""

import sqlite3
import stat
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from muxtower.agents.agy_files import LOGS, PUBLIC, default_home, public_file, safe_home, valid_id
from muxtower.agents.home import shipped_spec
from muxtower.infra.pane_files import pane_files
from muxtower.infra.pane_reads import once_per_pane
from muxtower.sessions.claude_processes import ClaudeProcess


@dataclass(frozen=True)
class _Evidence:
    cid: str | None = None
    accept_hint: bool | None = False  # None defers a transient failure without consuming the hint.


class AgyProcesses:
    def __init__(self, home: Path, proc: Path, binary: str, runtime: str) -> None:
        self.home, self.proc, self.binary, self.runtime = home, proc, binary, runtime
        # The documented headless wrapper execs the shipped binary in the same PID.
        if Path(binary).name.endswith("-headless") and (spec := shipped_spec(runtime)):
            if Path(binary).name == Path(spec.binary).name + "-headless":
                self.binary = spec.binary
        self._titles: dict[str, tuple[tuple[int, int], str | None]] = {}

    @once_per_pane
    def _current(self, pid: int) -> _Evidence:
        try:
            if self.home != default_home() or not safe_home():
                return _Evidence()
            presence = self.home / "presence"
            root = self.home.resolve()
            if presence.is_symlink():
                return _Evidence()
            if not presence.exists():
                return _Evidence(accept_hint=True)
            if not presence.is_dir():
                return _Evidence()
            ids = set()
            files = pane_files(pid, self.binary, self.proc)
            if files is None:
                return _Evidence()
            for name in files:
                if not name.endswith(".lock"):
                    continue
                lock = Path(name)
                if lock.parent not in (presence, root / "presence") or not valid_id(lock.stem):
                    continue
                info = lock.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    return _Evidence()
                ids.add(lock.stem)
            if len(ids) == 1:
                return _Evidence(cid=ids.pop())
            return _Evidence(accept_hint=not ids)
        except BlockingIOError:
            return _Evidence(accept_hint=None)
        except (OSError, RuntimeError):
            return _Evidence()

    def matches_home(self, launch_home: str | None) -> bool:
        return self.home == default_home() and launch_home in (None, str(self.home))

    def accepts_hint(self, pane_pid: int) -> bool | None:
        return self._current(pane_pid).accept_hint

    def transcript_for(self, agent_id: str) -> str | None:
        if not valid_id(agent_id) or self.home != default_home():
            return None
        path = str(self.home.joinpath("brain", agent_id, *LOGS, PUBLIC))
        return path if public_file(path) else None

    def transcript(self, pane_pid: int, screen: str = "") -> str | None:
        cid = self._current(pane_pid).cid
        return self.transcript_for(cid) if cid else None

    def name(self, pane_pid: int, screen: str = "") -> str | None:
        cid = self._current(pane_pid).cid
        if not cid:
            return None
        database = self.home / "conversation_summaries.db"
        try:
            info = database.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return None
            stamp = info.st_ino, info.st_mtime_ns
            if (known := self._titles.get(cid)) and known[0] == stamp:
                return known[1]
            uri = database.as_uri() + "?mode=ro&immutable=1"
            with closing(sqlite3.connect(uri, uri=True, timeout=0)) as db:
                db.set_progress_handler(lambda: 1, 50000)
                row = db.execute(
                    "SELECT substr(title,1,80) FROM conversation_summaries WHERE conversation_id=? LIMIT 1", (cid,)
                ).fetchone()
            title = row[0].strip() or None if row and isinstance(row[0], str) else None
            if len(self._titles) >= 512:
                self._titles.clear()
            self._titles[cid] = stamp, title
            return title
        except (OSError, sqlite3.Error, ValueError):
            return None

    def remote_id(self, pane_pid: int, screen: str = "") -> None:
        return None

    def running(self) -> dict[str, ClaudeProcess]:
        return {}
