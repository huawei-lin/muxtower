"""Which Antigravity CLI session a tmux pane runs.

While an `agy` session is active its process holds open a presence lock file at
`<antigravity home>/presence/<conversation_id>.lock`. That UUID locates both the
conversation's transcript (`brain/<id>/.system_generated/logs/transcript_full.jsonl`,
falling back to `transcript.jsonl`) and its title in `conversation_summaries.db`
(read-only, never writing). This lets adopted panes and daemon restarts recover
Conversation mode and titles without waiting for a new hook event."""

import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from muxtower.infra.procfs import Children, family, open_files, process_alive, start_ticks
from muxtower.sessions.claude_processes import ClaudeProcess

SEARCH_DEPTH = 3
TITLE_TTL_SECONDS = 60.0  # cached conversation title TTL (avoids reopening SQLite every tick)
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
LOCK_ID = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.lock$")
SUMMARIES_DB = "conversation_summaries.db"
TRANSCRIPT_FILES = ("transcript_full.jsonl", "transcript.jsonl")


def default_antigravity_home() -> Path:
    return Path.home() / ".gemini" / "antigravity-cli"


class AntigravityProcesses:
    def __init__(self, antigravity_home: Path | None = None, proc: Path = Path("/proc")) -> None:
        self.home = (antigravity_home or default_antigravity_home()).resolve()
        self.presence_dir = self.home / "presence"
        self.presence = str(self.presence_dir) + os.sep
        self.proc = proc
        # pane_pid -> (conversation_id | None, presence_dir mtime_ns, pane start_ticks)
        self._conv_cache: dict[int, tuple[str | None, int, str | None]] = {}
        # conversation_id -> (cached_at monotonic, title | None)
        self._titles: dict[str, tuple[float, str | None]] = {}

    def _contains(self, path: Path | str) -> bool:
        try:
            return Path(path).resolve().is_relative_to(self.home)
        except (OSError, RuntimeError):
            return False

    def _presence_mtime_ns(self) -> int | None:
        try:
            return self.presence_dir.stat().st_mtime_ns
        except OSError:
            return None

    def _conversation_id(self, pane_pid: int) -> str | None:
        """The conversation UUID held open by a presence lock in this pane's process tree."""
        mtime_ns = self._presence_mtime_ns()
        if mtime_ns is None:
            self._conv_cache.pop(pane_pid, None)
            return None
        ticks = start_ticks(pane_pid, self.proc)
        cached = self._conv_cache.get(pane_pid)
        if cached is not None:
            conv_id, cached_mtime, cached_ticks = cached
            if (
                cached_mtime == mtime_ns
                and cached_ticks == ticks
                and process_alive(pane_pid, self.proc)
                and (conv_id is None or (self.presence_dir / f"{conv_id}.lock").is_file())
            ):
                return conv_id
        pids = list(family(pane_pid, Children(self.proc), SEARCH_DEPTH))
        found: str | None = None
        for path in open_files(pids, self.proc):
            if not path.startswith(self.presence) or not self._contains(path):
                continue
            if match := LOCK_ID.search(path):
                found = match.group(1)
                break
        if len(self._conv_cache) > 512:
            for stale in [p for p in self._conv_cache if not process_alive(p, self.proc)]:
                del self._conv_cache[stale]
        if process_alive(pane_pid, self.proc):
            self._conv_cache[pane_pid] = (found, mtime_ns, ticks)
        return found

    def _query(self, sql: str, args: tuple[object, ...]) -> list[tuple[object, ...]]:
        database = self.home / SUMMARIES_DB
        if not database.is_file() or not self._contains(database):
            return []
        try:
            with closing(sqlite3.connect(f"file:{database}?mode=ro", uri=True, timeout=1)) as db:
                return db.execute(sql, args).fetchall()
        except sqlite3.Error:
            return []

    def remote_id(self, pane_pid: int, screen: str = "") -> str | None:
        return None

    def transcript_for(self, agent_id: str) -> str | None:
        if not UUID.fullmatch(agent_id):
            return None
        logs = self.home / "brain" / agent_id / ".system_generated" / "logs"
        for filename in TRANSCRIPT_FILES:
            candidate = logs / filename
            if candidate.is_file() and self._contains(candidate):
                return str(candidate)
        return None

    def transcript(self, pane_pid: int, screen: str = "") -> str | None:
        conv_id = self._conversation_id(pane_pid)
        return self.transcript_for(conv_id) if conv_id else None

    def name(self, pane_pid: int, screen: str = "") -> str | None:
        conv_id = self._conversation_id(pane_pid)
        if not conv_id:
            return None
        now = time.monotonic()
        cached = self._titles.get(conv_id)
        if cached is not None and now - cached[0] < TITLE_TTL_SECONDS:
            return cached[1]
        row = next(
            iter(self._query("SELECT title FROM conversation_summaries WHERE conversation_id = ?", (conv_id,))),
            None,
        )
        title = str(row[0]).strip() if row and row[0] else ""
        result = title[:80] if title else None
        if len(self._titles) > 512:
            for stale in [k for k, (at, _) in self._titles.items() if now - at >= TITLE_TTL_SECONDS]:
                del self._titles[stale]
        self._titles[conv_id] = (now, result)
        return result

    def running(self) -> dict[str, ClaudeProcess]:
        return {}
