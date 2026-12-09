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
from contextlib import closing
from pathlib import Path

from muxtower.infra.procfs import Children, family, open_files
from muxtower.sessions.claude_processes import ClaudeProcess

SEARCH_DEPTH = 3
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
LOCK_ID = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.lock$")
SUMMARIES_DB = "conversation_summaries.db"
TRANSCRIPT_FILES = ("transcript_full.jsonl", "transcript.jsonl")


def default_antigravity_home() -> Path:
    return Path.home() / ".gemini" / "antigravity-cli"


class AntigravityProcesses:
    def __init__(self, antigravity_home: Path | None = None, proc: Path = Path("/proc")) -> None:
        self.home = (antigravity_home or default_antigravity_home()).resolve()
        self.presence = str(self.home / "presence") + os.sep
        self.proc = proc

    def _contains(self, path: Path | str) -> bool:
        try:
            return Path(path).resolve().is_relative_to(self.home.resolve())
        except (OSError, RuntimeError):
            return False

    def _conversation_id(self, pane_pid: int) -> str | None:
        """The conversation UUID held open by a presence lock in this pane's process tree."""
        pids = list(family(pane_pid, Children(self.proc), SEARCH_DEPTH))
        for path in open_files(pids, self.proc):
            if not path.startswith(self.presence) or not self._contains(path):
                continue
            if match := LOCK_ID.search(path):
                return match.group(1)
        return None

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
        row = next(
            iter(self._query("SELECT title FROM conversation_summaries WHERE conversation_id = ?", (conv_id,))),
            None,
        )
        title = str(row[0]).strip() if row and row[0] else ""
        return title[:80] if title else None

    def running(self) -> dict[str, ClaudeProcess]:
        return {}
