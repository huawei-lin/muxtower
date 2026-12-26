"""Which Codex session a tmux pane runs.

Codex keeps no file per process (Claude Code does), but while a session runs its process holds the
session's rollout file open for appending: the pane's process, or one it started, has an open file
`<codex home>/sessions/…/rollout-<time>-<thread id>.jsonl`. The rollout is the transcript; the thread's
name (what `/rename` set, else its title) is in Codex's state database, read without writing. A
session's rollout is only created with its first message, so a fresh Codex has none yet. Codex has no
Remote Control, so no remote id.

Since 0.16x a plain `codex` is a client of Codex's shared app-server, and that process, not the pane's,
holds the rollout. Then the thread is found in the state database from what the pane's `codex` process
says of itself: a thread id on its command line (`codex resume <id>`), else the interactive threads
(`originator = 'codex-tui'`) of its folder that were active since it started and are not held open by a Codex of
its own (muxtower's launched ones are), the one whose first message the pane shows, else the most
recently active. Two Codex in one folder that have scrolled their first messages away can still swap.
"""

import os
import re
import sqlite3
import time
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from muxtower.agents.codex.goals import goal_label
from muxtower.agents.codex.metadata import classify, indexed, managed_path, metadata, query, rollout_parent
from muxtower.agents.home import within
from muxtower.infra.file_version import FileVersion
from muxtower.infra.pane_reads import once_per_pane
from muxtower.infra.procfs import Children, all_commands, argv_of, cwd_of, family, open_files, read_afresh, started_at
from muxtower.sessions.claude_processes import ClaudeProcess

SEARCH_DEPTH = 3
THREAD_ID = re.compile(r"rollout-.*-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
SHARED_TTL_SECONDS = 3.0  # an answer is kept this long when no thread was found, FOUND_TTL_SECONDS when one was
FOUND_TTL_SECONDS = 10.0
FORGET_SECONDS = 120.0  # an answer for a pane nobody has asked about for this long is dropped
START_SLACK_SECONDS = 5
CANDIDATES = 20
SEEN_CHARS = 60  # of a first message, enough to tell it from the others
# With any of these on its command line Codex runs in its own process, not as a client of the shared app-server.
EMBEDDED = ("-c", "--config", "--enable", "--disable", "--search")


def is_codex_client(argv: list[str], binary: str) -> bool:
    """A Codex someone types into (not an app-server, an `exec` run or an MCP server): `binary` is the
    runtime's executable (`RuntimeConfig.binary`), as argv names it."""
    return os.path.basename(argv[0]) == os.path.basename(binary) and not {"app-server", "exec", "mcp-server"} & set(
        argv[1:3]
    )


def runs_embedded(argv: list[str]) -> bool:
    return any(
        a in EMBEDDED or a.startswith(("--config=", "--enable=", "--disable=", "-c")) and "=" in a for a in argv[1:]
    )


def _fork_source(argv: list[str]) -> str | None:
    """The UUID after fork names the input. Ignore words in a trailing prompt."""
    args = argv[1 : argv.index("--")] if "--" in argv else argv[1:]
    if "fork" not in args or "resume" in args:
        return None
    return next((a for a in args[args.index("fork") + 1 :] if UUID.fullmatch(a)), None)


class CodexProcesses:
    def __init__(self, codex_home: Path, proc: Path = Path("/proc"), shared: bool = True, *, binary: str) -> None:
        self._cached = lru_cache(maxsize=256)(classify)
        self.binary = binary  # the runtime's executable (`RuntimeConfig.binary`): which processes are its clients
        self.home = codex_home  # the Codex runtime's home (`agents/home.py` runtime_home)
        self.proc = proc
        self.shared = shared  # the threads of the shared app-server can be driven from here (`SharedCodexSource`)
        self._found: dict[int, tuple[float, tuple[str, str] | None]] = {}  # pane pid -> (when, thread)
        self._seen: tuple[float, dict[int, list[str]], set[Path]] = (-SHARED_TTL_SECONDS, {}, set())

    def _session_file(self, path: str) -> Path | None:
        """The kernel names an open file by its real path. The database and home may use a symlink.
        Compare their targets, keeping both the sessions directory and the file inside this account."""
        try:
            root = self.home.resolve(strict=True)
            sessions = (root / "sessions").resolve(strict=True)
            if sessions == root or not sessions.is_relative_to(root):
                return None
            target = Path(path).resolve(strict=True)
            return target if target.is_relative_to(sessions) and target.is_file() else None
        except (OSError, RuntimeError, ValueError):
            return None

    def _classification(self, path: str) -> tuple[str | None, bool]:
        try:
            return self._cached(FileVersion.of(path, os.stat(path)))
        except (OSError, ValueError):
            return None, False

    def main_hint(self, home: str, path: str) -> str | None:
        return self._classification(path)[0] if managed_path(home, path) else None

    @once_per_pane
    def open_threads(self, pane_pid: int) -> tuple[tuple[str, ...], bool]:
        """An attachment may be open after the first main file and before its first hook."""
        pids = list(family(pane_pid, Children(self.proc), SEARCH_DEPTH))
        mains = []
        side = False
        for path in open_files(pids, self.proc):
            if not path.endswith(".jsonl") or not THREAD_ID.search(path) or not self._session_file(path):
                continue
            main, attachment = self._classification(path)
            if main:
                mains.append(path)
            side |= attachment
        return tuple(mains), side

    def only_root(self, pane_pid: int, thread: str) -> bool | None:
        """Unlike `open_threads`, an incomplete, unnamed or helper file of the account makes it unknown (None).
        Read afresh, also in a capture round: it clears a conflict, which nothing read before that one may."""
        found, others = False, False
        with read_afresh():
            opened = open_files(list(family(pane_pid, Children(self.proc), SEARCH_DEPTH)), self.proc)
        for path in opened:
            if not path.endswith(".jsonl") or not self._session_file(path):
                continue
            main = self._classification(path)[0]
            if main is None:
                return None
            found, others = found or main == thread, others or main != thread
        return not others if found else None

    @once_per_pane
    def _rollout(self, pane_pid: int) -> str | None:
        mains, _ = self.open_threads(pane_pid)
        if not mains:
            return None
        # Keep all open files as conflict evidence. For display, exclude the file
        # the CLI is reading to create the branch, even if it opened that first.
        pid = self._tui(pane_pid)
        source = _fork_source(argv_of(pid, self.proc) or []) if pid else None
        return next((path for path in mains if not source or not path.endswith(f"-{source}.jsonl")), None)

    def _query(self, sql: str, args: tuple[object, ...]) -> list[tuple[object, ...]]:
        return query(self.home, sql, args)

    def _tui(self, pane_pid: int) -> int | None:
        """The pane's interactive `codex` process (not an app-server or a hook relay)."""
        for pid in family(pane_pid, Children(self.proc), SEARCH_DEPTH):
            if (argv := argv_of(pid, self.proc)) and is_codex_client(argv, self.binary):
                return pid
        return None

    def _clients(self) -> tuple[dict[int, list[str]], set[Path]]:
        """Every Codex someone types into on this machine, and the rollouts those hold open themselves (those
        threads are theirs, not the shared app-server's). Looked at once for all panes, every few seconds."""
        at, clients, held = self._seen
        if time.monotonic() - at >= SHARED_TTL_SECONDS:
            clients = {pid: argv for pid, argv in all_commands(self.proc).items() if is_codex_client(argv, self.binary)}
            held = {
                target
                for f in open_files(clients, self.proc)
                if f.endswith(".jsonl") and (target := self._session_file(f)) is not None
            }
            self._seen = (time.monotonic(), clients, held)
        return clients, held

    def _shared_thread(self, pane_pid: int, screen: str) -> tuple[str, str] | None:
        """(thread id, rollout) of a Codex that runs in the shared app-server, from the state database."""
        now = time.monotonic()
        for gone in [p for p, (at, _) in self._found.items() if now - at > FORGET_SECONDS]:
            del self._found[gone]
        at, found = self._found.get(pane_pid, (-FOUND_TTL_SECONDS, None))
        if now - at < (FOUND_TTL_SECONDS if found else SHARED_TTL_SECONDS):
            if found and (not within(self.home, found[1]) or self._classification(found[1])[0] != found[0]):
                return None
            return found
        found = self._lookup(pane_pid, screen)
        self._found[pane_pid] = (now, found)
        return found

    def _lookup(self, pane_pid: int, screen: str) -> tuple[str, str] | None:
        pid = self._tui(pane_pid)
        if pid is None:
            return None
        argv, cwd = argv_of(pid, self.proc) or [], cwd_of(pid, self.proc)
        if not cwd or runs_embedded(argv):  # one with an app-server of its own is not in the shared one
            return None
        source = _fork_source(argv)
        named = next((m.group() for a in argv[1:] if (m := UUID.fullmatch(a))), None)  # codex resume <id>
        if named and not source:
            rows = self._query("SELECT id, rollout_path, '' FROM threads WHERE id = ? AND archived = 0", (named,))
            return (
                (str(rows[0][0]), str(rows[0][1]))
                if rows
                and os.path.isfile(str(rows[0][1]))
                and within(self.home, str(rows[0][1]))
                and self._classification(str(rows[0][1]))[0] == named
                else None
            )
        started = started_at(pid, self.proc) or 0.0
        rows = self._query(
            "SELECT id, rollout_path, first_user_message, created_at FROM threads "
            "WHERE originator = 'codex-tui' AND archived = 0 AND cwd = ? AND updated_at >= ? "
            "ORDER BY updated_at DESC, created_at DESC LIMIT ?",
            (cwd, int(started) - START_SLACK_SECONDS, CANDIDATES),
        )
        clients, held = self._clients()
        rows = [
            r
            for r in rows
            if (target := self._session_file(str(r[1]))) is not None
            and target not in held
            and self._classification(str(r[1]))[0] == r[0]
        ]
        if source:
            # A fork and its parent can show the very same first prompt. Require one new
            # standalone rollout with explicit lineage, never the most recently updated one.
            forks = [
                r
                for r in rows
                if started
                and isinstance(r[3], int)
                and r[3] >= int(started) - START_SLACK_SECONDS
                and r[0] != source
                and (metadata(str(r[1])) or {}).get("forked_from_id") == source
            ]
            return (str(forks[0][0]), str(forks[0][1])) if len(forks) == 1 else None
        seen = " ".join(screen.split()).lower()
        shown = [r for r in rows if (first := " ".join(str(r[2]).split()).lower()[:SEEN_CHARS]) and first in seen]
        if not shown:
            # Nothing on the screen says which. If another Codex of the shared app-server runs in this folder,
            # any of them could be the one; with none, the most recent one is.
            peers = [p for p, a in clients.items() if p != pid and not runs_embedded(a) and cwd_of(p, self.proc) == cwd]
            if peers:
                return None
        rows = shown or rows
        return (
            (str(rows[0][0]), str(rows[0][1]))
            if rows and os.path.isfile(str(rows[0][1])) and within(self.home, str(rows[0][1]))
            else None
        )

    def _thread(self, pane_pid: int, screen: str) -> tuple[str, str] | None:
        rollout = self._rollout(pane_pid)
        found = THREAD_ID.search(rollout) if rollout else None
        return (found.group(1), rollout) if found and rollout else self._shared_thread(pane_pid, screen)

    def remote_id(self, pane_pid: int, screen: str = "") -> str | None:
        """The thread of a Codex that runs in the shared app-server, which is where it can be driven from
        (`SharedCodexSource`); one with an app-server of its own is only a terminal."""
        if not self.shared or self._rollout(pane_pid):
            return None
        thread = self._shared_thread(pane_pid, screen)
        return thread[0] if thread else None

    def transcript(self, pane_pid: int, screen: str = "") -> str | None:
        thread = self._thread(pane_pid, screen)
        return thread[1] if thread else None

    def name(self, pane_pid: int, screen: str = "") -> str | None:
        thread = self._thread(pane_pid, screen)
        if not thread:
            return None
        row = next(iter(self._query("SELECT name, title FROM threads WHERE id = ?", (thread[0],))), None)
        name = next((str(v).strip() for v in row or () if v and str(v).strip()), None)
        return name[:80] if name else None

    def goal_for(self, transcript: str) -> str | None:
        """The goal belongs to one thread and account. Older installs have no goal store."""
        match = THREAD_ID.search(transcript)
        if not match or not managed_path(str(self.home), transcript):
            return None
        database = self.home / "goals_1.sqlite"
        if not database.is_file() or not within(self.home, database):
            return None
        try:
            with closing(sqlite3.connect(database.absolute().as_uri() + "?mode=ro", uri=True, timeout=0)) as db:
                row = db.execute(
                    "SELECT status, substr(objective, 1, 2048) FROM thread_goals WHERE thread_id = ?", (match[1],)
                ).fetchone()
        except sqlite3.Error:
            return None
        return goal_label(*row) if row else None

    def transcript_for(self, agent_id: str) -> str | None:
        # A session kept before helpers were filtered may still name a child.
        seen: set[str] = set()
        while agent_id not in seen and (path := self._path(agent_id)):
            seen.add(agent_id)
            parent = rollout_parent(path)
            if parent is None:
                return path
            agent_id = parent
        return None

    def _path(self, agent_id: str) -> str | None:
        if not UUID.fullmatch(agent_id):
            return None
        if raw := indexed(str(self.home), agent_id, timeout=1):
            path = Path(raw)
            if path.is_file() and path.resolve().is_relative_to(self.home.resolve()):
                return str(path)
        for directory in ("sessions", "archived_sessions"):
            for path in (self.home / directory).rglob(f"rollout-*-{agent_id}.jsonl"):
                if path.is_file() and path.resolve().is_relative_to(self.home.resolve()):
                    return str(path)
        return None

    def running(self) -> dict[str, ClaudeProcess]:
        return {}
