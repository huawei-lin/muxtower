"""Reads each session's agent log as it grows (`readers.py`), keeps every response it finds (`store.py`), and
knows each session's context now, for its card (`context`). The detail is worked out when asked (`detail.py`).

One poll loop: each round reads what the logs gained since the last (from the offset kept, at most READ_BUDGET
bytes a round, whole lines only); a log replaced at its path (another file) is read again from its start, which
counts nothing twice. A session whose agent went on in another log (/clear, a resume) is read there; the logs it
had before stay counted. Kept in SQLite, so a restart or a log the agent removed loses nothing counted.

A reader whose source is an agent's store (`readers.py`, "store") is read the same way, by a cursor in place of
an offset: each of the agent's conversations a session showed is a "log" (its locator), up to STORE_BATCH parts a
round each. A store missing or that cannot be read reads nothing (logged once per file) and stops no round. A
conversation read to its end is not asked again while its store's files are as they were (`_stamp`): its query
walks every part the conversation has (OpenCode's index is on its session alone), so an idle pane asks nothing."""

import asyncio
import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any, BinaryIO, cast

from muxtower.agents.agy_files import open_public, public_file
from muxtower.errors import Unavailable
from muxtower.infra.bus import EventBus
from muxtower.tokens.compact import compact_window
from muxtower.tokens.detail import detail
from muxtower.tokens.models import CacheState, SessionContext, SessionUsage, ThresholdSource
from muxtower.tokens.readers import (
    USAGE_READERS,
    InUse,
    LineReader,
    Reading,
    Response,
    StoreReader,
    UsageReader,
    source_of,
)
from muxtower.tokens.spec import UsageConfig
from muxtower.tokens.store import LogRead, TokenStore

logger = logging.getLogger("muxtower.tokens")

POLL_SECONDS = 10.0
WOKEN_SECONDS = 0.5  # from a change of model seen on a screen to the read: its log is written about then
CATCH_UP_SECONDS = 2.0  # between rounds while a log's history is still being read (a round costs ~0.1 s of CPU)
READ_BUDGET = 16 * 1024 * 1024  # bytes read a round, over every log: a first read of a long log takes a few rounds
SLOW_ROUND = 0.5  # seconds: a round that took longer halves the next one's budget (back up as rounds go quick)
MIN_BUDGET = 1024 * 1024
NICER = 10  # the reading thread's priority, below the daemon's (Linux: per thread)
WARN_EVERY = 3600.0
# Of a log read before the model in use was kept: how much of its end is looked through for it, a try after another
# (a tool's images can fill the first).
TAILS = (1024 * 1024, 32 * 1024 * 1024)
STORE_BATCH = 500  # parts of one conversation read a round from an agent's store (its history: a few rounds)


@dataclass(frozen=True)
class Watched:
    """A session whose agent's log is read, as the app wires it (`wiring.py`)."""

    session_id: str
    usage: UsageConfig
    path: str | None  # its log now; None: none known (an archived or a sleeping session: its logs as last read)
    thread: str | None  # that log's conversation id
    source: str  # what is read, as people read it
    home: Path | None = None  # the agent's home (its account's), for its settings
    cwd: str | None = None
    also: tuple[str, ...] = ()  # read too: the agent's other conversations the session showed (a store's locators)


def window_of(watched: Watched, reading: Reading | None) -> int | None:
    """The model's whole window: its TOML entry's, else its log's, else the runtime's default."""
    usage, model = watched.usage, reading.model if reading else None
    entry = usage.model(model)
    return (entry.context_window if entry else None) or (reading.window if reading else None) or usage.context_window


def threshold_of(
    watched: Watched, reading: Reading | None, read_window: Callable[..., int | None] = compact_window,
    observed: tuple[int, datetime] | None = None, peak: int = 0, borrowed: tuple[int, datetime] | None = None,
) -> tuple[int | None, ThresholdSource | None]:  # fmt: skip
    """Blocking (reads settings files). Where the agent compacts, most trusted first: the window its owner set,
    the context its last automatic compaction of this model was at (`observed`: the tokens, when), else another
    session's (`borrowed`), the TOML's guess at its own "auto" window, the model's window; never past the model's
    window. Else unknown.

    The TOML's guess is passed over once this session's context on that model went past it, now or ever (`peak`:
    its largest request on the model): it compacts elsewhere. Never for another session's context: it may have a
    window of its own that is not read (its environment, a managed setting). Its own observed compaction comes
    proved right (a reader drops one a later context of its log went past before the next). A borrowed one was
    never tested by this session's contexts: it is passed over once this session's context on that model went
    past it, now or ever, like the guess (this one compacts elsewhere: its window may be set where it is not
    read). The owner's setting is kept even when the context is past it (it is said to be `over`)."""
    usage = watched.usage
    model = reading.model if reading else None
    tokens = reading.tokens if reading and reading.tokens else 0
    entry = usage.model(model)
    window = window_of(watched, reading)

    def capped(value: int) -> int:
        return min(value, window) if window else value

    if usage.compact is not None:
        if (set_to := read_window(usage.compact, watched.home, watched.cwd, model)) is not None:
            return capped(set_to), ThresholdSource.SETTING
    if observed and observed[0]:
        return capped(observed[0]), ThresholdSource.OBSERVED
    if borrowed and borrowed[0] and max(tokens, peak) <= borrowed[0]:
        return capped(borrowed[0]), ThresholdSource.OBSERVED
    if entry and entry.auto_compact and max(tokens, peak) <= capped(entry.auto_compact):
        return capped(entry.auto_compact), ThresholdSource.MODEL_DEFAULT
    return (window, ThresholdSource.MODEL) if window else (None, None)


def history_read(log: LogRead) -> int | None:
    """How much of a log is read while it is still being caught up with, in percent; None once read to its end."""
    if log.state.get("caught_up"):
        return None
    size = log.state.get("size")
    return min(99, int(log.offset * 100 / size)) if isinstance(size, int) and size > 0 else 0


def _line_end(f: BinaryIO) -> int:
    """How far past where `f` is its line ends (its newline included), or to its end."""
    skipped = 0
    while chunk := f.read(1024 * 1024):
        if (at := chunk.find(b"\n")) >= 0:
            return skipped + at + 1
        skipped += len(chunk)
    return skipped


def _lower_priority() -> None:
    """The reading thread yields to the rest of the daemon (its event loop above all): on Linux a thread's nice
    value is its own, set by its id; elsewhere, or where it cannot be, as it is."""
    if sys.platform != "linux":  # elsewhere a thread's native id is not a process id: it could name another
        return
    try:
        tid = threading.get_native_id()
        os.setpriority(os.PRIO_PROCESS, tid, min(19, os.getpriority(os.PRIO_PROCESS, tid) + NICER))
    except (AttributeError, OSError):
        pass


def _tail_in_use(watched: Watched, log: LogRead) -> InUse | None:
    """Blocking. The model in use as the end of what was read of a log says it; None: it does not, or is gone."""
    public = watched.usage.reader == "agy-jsonl"
    if public and not public_file(log.path):
        return None
    for size in TAILS:
        reader = cast(LineReader, USAGE_READERS[watched.usage.reader](None))
        start = max(0, log.offset - size)
        try:
            with open_public(log.path) if public else open(log.path, "rb") as f:
                f.seek(start)
                data = f.read(log.offset - start)
        except OSError:
            return None
        for line in data.splitlines()[1 if start else 0 :]:  # the first may be cut
            reader.feed(line)
        if (found := reader.in_use()) is not None or not start:
            return found
    return None


def _file_id(stat: os.stat_result) -> str:
    return f"{stat.st_dev}:{stat.st_ino}"


RACY_NS = 1_000_000_000  # a file changed this recently may change again within its modification time's tick


def _stamp(file: str, stat: os.stat_result) -> list[int | None] | None:
    """A store's files as they are: the database's and its write-ahead log's modification time and size (SQLite
    in WAL mode, as OpenCode runs it, writes to the log first). An empty log is as none: opening the store
    creates one, our read-only reads too. Taken before a read: a write during it is read next time.

    None (never trusted, so the next round asks again) while either was changed within the last second (git's
    racy-index rule): a modification time moves once a kernel tick, and a write-ahead log reused after a reset
    keeps its size, so a commit just after this read, in the same tick, would leave both as they were."""
    try:
        wal: os.stat_result | None = os.stat(file + "-wal")
    except OSError:
        wal = None
    if wal is not None and wal.st_size == 0:
        wal = None
    if time.time_ns() - max(stat.st_mtime_ns, wal.st_mtime_ns if wal else 0) < RACY_NS:
        return None
    return [stat.st_mtime_ns, stat.st_size, wal.st_mtime_ns if wal else None, wal.st_size if wal else None]


class TokenUsage:
    def __init__(self, store: TokenStore, watched: Callable[[], list[Watched]]) -> None:
        self.store = store
        self.watched = watched
        self._lock = threading.Lock()  # guards the caches below; never held across I/O
        self._logs: dict[str, dict[str, LogRead]] = {}  # session → path → how far read (loaded once from the store)
        self._contexts: dict[str, SessionContext] = {}
        self._in_use: dict[str, InUse] = {}  # what each session's logs last said it works with
        self._peaks: dict[str, dict[str, int]] = {}  # session → model → its largest request (loaded once)
        # session → its latest conversation's first response (tokens, when), loaded again after a new log is read
        self._firsts: dict[str, tuple[int, datetime] | None] = {}
        self._warned: dict[str, float] = {}
        self.behind = False  # a log's history was still being read at the last round
        self.budget = READ_BUDGET  # bytes the next round may read
        self.clock: Callable[[], float] = time.monotonic
        self._loop: asyncio.AbstractEventLoop | None = None
        self._woken = asyncio.Event()

    def wake(self) -> None:
        """From any thread: read the logs soon instead of at the next round."""
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._woken.set)

    # --- what the card shows ------------------------------------------------------------------------

    def context(self, session_id: str) -> SessionContext | None:
        with self._lock:
            return self._contexts.get(session_id)

    def in_use(self, session_id: str) -> InUse | None:
        with self._lock:
            return self._in_use.get(session_id)

    def logs(self, session_id: str) -> list[LogRead]:
        """Blocking. Every log read for the session, last read last."""
        with self._lock:
            known = self._logs.get(session_id)
        if known is None:
            return self.store.logs(session_id)
        return sorted(known.values(), key=lambda log: log.read_at)

    # --- reading --------------------------------------------------------------------------------------

    def poll(self) -> bool:
        """Blocking. One round over every watched session; whether a card's context changed. Logs read to their
        end are read first (what they gained is small and makes a card current); those still catching up with
        their history share what is left of the round's budget."""
        budget, changed, started = self.budget, False, self.clock()
        every = {w.session_id: w for w in self.watched()}
        live = {sid: w for sid, w in every.items() if w.path}
        for watched in sorted(live.values(), key=lambda w: not self._caught_up(w)):
            try:
                budget -= self._read(watched, budget)
            except Exception:  # one session's log must not stop the others
                logger.exception("token usage of session %s not read", watched.session_id)
        self.behind = not all(self._caught_up(w) for w in live.values())
        readings = {sid: self._reading(w) for sid, w in live.items()}
        settings = {sid: self._setting(w, readings[sid]) for sid, w in live.items()}
        # Where agents compacted on their own, each model's latest of every session that has no window set (one that
        # has compacts where it was told, which says nothing of the others): evidence for all of them.
        pooled: dict[str, tuple[int, datetime]] = {}
        for sid, found in readings.items():
            if found is None or settings[sid] is not None:
                continue
            for model, seen in found[1].items():
                if model not in pooled or seen[1] > pooled[model][1]:
                    pooled[model] = seen
        for sid, watched in live.items():
            try:
                context = self._context(watched, readings[sid], settings[sid], pooled)
            except Exception:
                logger.exception("token context of session %s not worked out", sid)
                continue
            with self._lock:
                if self._contexts.get(sid) != context:
                    changed = True
                    if context is None:
                        self._contexts.pop(sid, None)
                    else:
                        self._contexts[sid] = context
        for sid, watched in every.items():
            try:
                using = self._seen_in_use(watched)
            except Exception:
                logger.exception("model in use of session %s not worked out", sid)
                continue
            with self._lock:
                was = self._in_use.pop(sid, None)
                if using is not None:
                    self._in_use[sid] = using
            changed |= (was and (was.model, was.effort)) != (using and (using.model, using.effort))
        with self._lock:
            for gone in set(self._in_use) - set(every):
                del self._in_use[gone]
            for gone in set(self._contexts) - set(live):  # archived, or no log any more: its card shows nothing
                del self._contexts[gone]
                changed = True
            for gone in set(self._logs) - set(every):
                del self._logs[gone]
            for gone in set(self._peaks) - set(live):
                del self._peaks[gone]
            for gone in set(self._firsts) - set(live):
                del self._firsts[gone]
        slow = self.clock() - started > SLOW_ROUND  # a busy machine: read less a round until it is quick again
        self.budget = max(MIN_BUDGET, self.budget // 2) if slow else min(READ_BUDGET, self.budget * 2)
        return changed

    def _caught_up(self, watched: Watched) -> bool:
        log = self._known(watched.session_id).get(watched.path or "")
        return bool(log and log.state.get("caught_up"))

    def _known(self, session_id: str) -> dict[str, LogRead]:
        with self._lock:
            known = self._logs.get(session_id)
        if known is None:
            known = {log.path: log for log in self.store.logs(session_id)}
            with self._lock:
                known = self._logs.setdefault(session_id, known)
        return known

    def _seen_in_use(self, watched: Watched) -> InUse | None:
        """Blocking (once for a log read before this was kept: its end). The model its current log says it works
        with, else the log read last that names one: a /clear's new log does not until its first response."""
        known, chosen = self._known(watched.session_id), None  # an effort chosen in a log that names no model yet
        make = USAGE_READERS[watched.usage.reader]
        for log in sorted(known.values(), key=lambda log: (log.path == watched.path, log.read_at), reverse=True):
            if not log.state.get("caught_up"):  # its history: what it says is past
                continue
            if "in_use" not in log.state:
                log = self._keep_in_use(watched, log)
            # A session switched to another agent keeps the logs of the one before.
            if log.state.get("reader") == watched.usage.reader and (seen := make(log.state).in_use()) is not None:
                if seen.model:
                    return replace(seen, effort=chosen.effort, effort_at=chosen.effort_at) if chosen else seen
                chosen = chosen or seen
        return chosen

    def _keep_in_use(self, watched: Watched, log: LogRead) -> LogRead:
        """Blocking. A log read by a release before the model in use was kept, with it."""
        if source_of(watched.usage.reader) == "store":  # its parts are not read again: the model alone
            last = USAGE_READERS[watched.usage.reader](log.state).reading() if "after" in log.state else None
            seen = InUse(last.model, None, last.at) if last and last.model else None
        else:
            seen = _tail_in_use(watched, log)
        state = {
            **log.state,
            "in_use": seen.state() if seen else None,
            "reader": watched.usage.reader if seen else None,
        }
        log = LogRead(log.path, log.thread, log.file_id, log.offset, state, log.read_at)
        self.store.save(watched.session_id, log, [])
        self._known(watched.session_id)[log.path] = log
        return log

    @staticmethod
    def _said(watched: Watched, reader: UsageReader) -> dict[str, Any]:
        seen = reader.in_use()
        return {**reader.state(), "in_use": seen.state() if seen else None, "reader": watched.usage.reader}

    def _read(self, watched: Watched, budget: int) -> int:
        """What the session's log gained, kept; the bytes read."""
        assert watched.path is not None
        if source_of(watched.usage.reader) == "store":
            spent = 0
            for path in dict.fromkeys((watched.path, *watched.also)):
                spent += self._read_store(watched, path, budget - spent)
            return spent
        path, known = watched.path, self._known(watched.session_id)
        thread = watched.thread or path
        before = known.get(path)
        if before is not None and before.state.get("caught_up") and "in_use" not in before.state:
            before = self._keep_in_use(watched, before)
        try:
            public = watched.usage.reader == "agy-jsonl"
            if public and not public_file(path):
                raise FileNotFoundError
            stat = os.stat(path, follow_symlinks=not public)
        except OSError as exc:
            self._warn(path, exc)
            if before is not None:
                known[path] = LogRead(path, before.thread, before.file_id, before.offset,
                                      {**before.state, "unreadable": True}, before.read_at)  # fmt: skip
            return 0
        fresh = before is None or before.file_id != _file_id(stat) or stat.st_size < before.offset
        if fresh:
            # A new log of a conversation read before (a resume in another file) goes on from where that one was.
            earlier = [log for log in known.values() if log.thread == thread and log.path != path]
            state = dict(max(earlier, key=lambda log: log.read_at).state) if earlier else {}
            offset = 0
        else:
            assert before is not None
            state, offset = {k: v for k, v in before.state.items() if k != "unreadable"}, before.offset
        if not fresh and offset == stat.st_size and "unreadable" not in (before.state if before else {}):
            if before is not None and not before.state.get("caught_up"):  # at its end, read before this said so
                log = LogRead(path, thread, before.file_id, offset, {**state, "caught_up": True, "size": offset},
                              datetime.now(UTC))  # fmt: skip
                self.store.save(watched.session_id, log, [])
                known[path] = log
            return 0
        if budget <= 0:  # the round's bytes are spent: next round
            return 0
        reader = cast(LineReader, USAGE_READERS[watched.usage.reader](state))
        responses: dict[str, Response] = {}
        try:
            with open_public(path) if public else open(path, "rb") as f:
                f.seek(offset)
                data = f.read(budget)
                at_end = len(data) < budget  # read to the file's end as it is: what is left is a line being written
                end = data.rfind(b"\n") + 1  # whole lines only: the rest is read next time, whole
                if not end and data and not at_end:  # one line longer than what this round may read
                    rest = f.read(max(0, READ_BUDGET - len(data)))  # read whole, up to a full round's bytes
                    if (cut := rest.find(b"\n")) >= 0:
                        data += rest[: cut + 1]
                        end = len(data)
                    elif len(data) + len(rest) >= READ_BUDGET:  # longer than a round ever reads (a tool's
                        end = len(data) + len(rest) + _line_end(f)  # images): passed over, no usage is that long
                        data = b""
                    # else: the file ends inside it, a line still being written: read whole next time
        except OSError as exc:
            self._warn(path, exc)
            return 0
        for line in data[:end].splitlines():
            if line.strip() and (response := reader.feed(line)) is not None:
                responses[response.id] = response  # its last line is the response
        size = max(stat.st_size, offset + len(data))
        state = {**self._said(watched, reader), "caught_up": at_end, "size": size}  # caught up: its reading is current
        log = LogRead(path, thread, _file_id(stat), offset + end, state, datetime.now(UTC))
        self.store.save(watched.session_id, log, list(responses.values()))
        known[path] = log
        with self._lock:
            if fresh and responses:  # a new log: maybe a new conversation, whose first response this holds
                self._firsts.pop(watched.session_id, None)
            if (peaks := self._peaks.get(watched.session_id)) is not None and reader.contexts_in_responses:
                for r in responses.values():
                    if r.model:
                        peaks[r.model] = max(peaks.get(r.model, 0), r.request_input)
        return end

    def _read_store(self, watched: Watched, path: str, budget: int) -> int:
        """What one of the agent's conversations in its store gained since the cursor, kept; the bytes read."""
        make = USAGE_READERS[watched.usage.reader]
        kind = cast(StoreReader, make(None))
        file, known = kind.file_of(path), self._known(watched.session_id)
        before = known.get(path)
        try:
            stat = os.stat(file)
        except OSError as exc:
            self._warn(file, exc)
            self._unreadable(watched.session_id, before)
            return 0
        if before is not None and before.state.get("caught_up") and "in_use" not in before.state:
            before = self._keep_in_use(watched, before)
        fresh = before is None or before.file_id != _file_id(stat)  # another store at that path: from its start
        state = {} if fresh or before is None else {k: v for k, v in before.state.items() if k != "unreadable"}
        stamp = _stamp(file, stat)
        if (
            stamp is not None
            and state.get("caught_up")
            and state.get("stamp") == stamp
            and not (before and before.state.get("unreadable"))
        ):
            return 0  # read to its end, and nothing written to the store since: not asked
        if budget <= 0 and not state.get("caught_up"):  # its history waits for the next round's bytes
            return 0
        reader = cast(StoreReader, make(state))
        try:
            batch = reader.fetch(path, STORE_BATCH, count="size" not in state)
        except Unavailable:  # missing, locked, another schema: logged once per file by the store
            self._unreadable(watched.session_id, before)
            return 0
        if not fresh and before is not None and not batch.rows and before.state == state and state.get("caught_up"):
            # Nothing new here (the store changed for another conversation): the stamp kept here only, not written.
            known[path] = LogRead(before.path, before.thread, before.file_id, before.offset,
                                  {**before.state, "stamp": stamp}, before.read_at)  # fmt: skip
            return 0
        responses: dict[str, Response] = {}
        for part in batch.parts:
            if (response := reader.feed_part(part)) is not None:
                responses[response.id] = response
        reader.passed(batch.last)
        offset = (0 if fresh or before is None else before.offset) + batch.rows
        size = batch.size if batch.size is not None else state.get("size")
        size = max(size if isinstance(size, int) else 0, offset)
        caught_up = batch.rows < STORE_BATCH
        said = {**self._said(watched, reader), "caught_up": caught_up, "size": size, "stamp": stamp}
        log = LogRead(path, kind.thread_of(path), _file_id(stat), offset, said, datetime.now(UTC))
        self.store.save(watched.session_id, log, list(responses.values()))
        known[path] = log
        return batch.read

    def _unreadable(self, session_id: str, before: LogRead | None) -> None:
        """A log (or store) that cannot be read now: marked so (its card says its numbers may be stale)."""
        if before is not None and not before.state.get("unreadable"):
            self._known(session_id)[before.path] = LogRead(
                before.path, before.thread, before.file_id, before.offset, {**before.state, "unreadable": True},
                before.read_at,
            )  # fmt: skip

    def _reading(self, watched: Watched) -> tuple[Reading, dict[str, tuple[int, datetime]]] | None:
        """Its current log's reading, once that log is read to its end (before, it is history: a reading from
        weeks ago would pass for now), and each model's last automatic compaction in any of its logs."""
        assert watched.path is not None
        known = self._known(watched.session_id)
        log = known.get(watched.path)
        if log is None or not log.state.get("caught_up"):
            return None
        make = USAGE_READERS[watched.usage.reader]
        reading = make(log.state).reading()
        if reading is None or reading.tokens is None:
            return None
        seen: dict[str, tuple[int, datetime]] = {}  # each model's latest automatic compaction, in any of its logs
        for other in known.values():
            for model, (tokens, at) in make(other.state).observed().items():
                if model not in seen or at > seen[model][1]:
                    seen[model] = (tokens, at)
        return reading, seen

    @staticmethod
    def _setting(watched: Watched, found: tuple[Reading, dict[str, tuple[int, datetime]]] | None) -> int | None:
        """Blocking (reads its settings files). The window its owner set for its agent's model, if any."""
        if found is None or watched.usage.compact is None:
            return None
        return compact_window(watched.usage.compact, watched.home, watched.cwd, found[0].model)

    def _context(
        self, watched: Watched, found: tuple[Reading, dict[str, tuple[int, datetime]]] | None, setting: int | None,
        pooled: dict[str, tuple[int, datetime]],
    ) -> SessionContext | None:  # fmt: skip
        if found is None:
            return None
        reading, seen = found
        assert reading.tokens is not None and watched.path is not None
        model = reading.model or ""
        threshold, source = threshold_of(
            watched, reading, lambda *_: setting, observed=seen.get(model), peak=self._peak(watched, model),
            borrowed=pooled.get(model),  # the latest of the others'
        )  # fmt: skip
        log = self._known(watched.session_id)[watched.path]
        ttl = USAGE_READERS[watched.usage.reader](log.state).cache_ttl()
        cache = (
            CacheState(ttl_seconds=ttl, expires_at=reading.at + timedelta(seconds=ttl),
                       premium=watched.usage.cache_write_premium)
            if ttl
            else None
        )  # fmt: skip
        return SessionContext(
            tokens=reading.tokens, threshold=threshold, threshold_source=source,
            share=min(1.0, round(reading.tokens / threshold, 4)) if threshold else None,
            over=bool(threshold and reading.tokens > threshold), window=window_of(watched, reading),
            model=reading.model, read_at=reading.at, stale=bool(log.state.get("unreadable")),
            cache=cache, fresh_start_tokens=self._fresh_start(watched),
        )  # fmt: skip

    def _fresh_start(self, watched: Watched) -> int | None:
        """Blocking (the first time: the store). About what a fresh start's context would be: the latest of its
        conversations' first responses and its first responses after a compaction."""
        sid = watched.session_id
        with self._lock:
            loaded = sid in self._firsts
            first = self._firsts.get(sid)
        if not loaded:
            first = self.store.first_turn(sid)
            with self._lock:
                self._firsts[sid] = first
        make = USAGE_READERS[watched.usage.reader]
        points = [p for p in (first, *(make(log.state).fresh() for log in self._known(sid).values())) if p]
        return max(points, key=lambda p: p[1])[0] if points else None

    def _peak(self, watched: Watched, model: str) -> int:
        """Blocking (the first time: the store). The session's largest context on the model, every thread: its
        largest request, where a response's input is a context; else what its reader kept, by its own measure."""
        make = USAGE_READERS[watched.usage.reader]
        if not make(None).contexts_in_responses:
            return max((make(log.state).peaks().get(model, 0) for log in self._known(watched.session_id).values()),
                       default=0)  # fmt: skip
        with self._lock:
            peaks = self._peaks.get(watched.session_id)
        if peaks is None:
            loaded = self.store.peaks(watched.session_id)
            with self._lock:
                peaks = self._peaks.setdefault(watched.session_id, loaded)
        return peaks.get(model, 0)

    def _warn(self, path: str, exc: OSError) -> None:
        now = time.monotonic()
        if now - self._warned.get(path, -WARN_EVERY) >= WARN_EVERY:
            self._warned[path] = now
            logger.warning("token usage: %s cannot be read: %s", path, exc.strerror or exc)

    def detail(self, watched: Watched, zone: tzinfo, zone_name: str) -> SessionUsage:
        """Blocking. Its usage in detail: its current log's conversation as the thread (an archived session: the
        log read last)."""
        sid = watched.session_id
        logs = self.logs(sid)
        current = next((log for log in logs if log.path == watched.path), logs[-1] if logs else None)
        if current is not None:
            logs = [*(log for log in logs if log is not current), current]
        thread = current.thread if current else None
        context = self.context(sid) if watched.path else None
        reading = history_read(current) if current is not None and watched.path == current.path else None
        return detail(
            sid, watched.usage, self.store.responses(sid), self.store.responses(sid, thread) if thread else [],
            logs, context, watched.source, zone, zone_name, datetime.now(UTC), reading,
        )  # fmt: skip

    def sweep(self, kept: set[str]) -> int:
        """Blocking. Drops what was counted for sessions muxtower keeps no more (neither live nor archived): ones
        that went while this daemon was not running to see them go. How many."""
        orphans = self.store.sessions() - kept
        for session_id in orphans:
            self.forget(session_id)
        if orphans:
            logger.info("token usage: dropped what was counted for %d sessions no longer kept", len(orphans))
        return len(orphans)

    def forget(self, session_id: str) -> None:
        """Blocking. The session is gone and no archived copy keeps it: what was counted for it goes too."""
        self.store.forget(session_id)
        with self._lock:
            self._logs.pop(session_id, None)
            self._contexts.pop(session_id, None)
            self._in_use.pop(session_id, None)

    async def run_loop(
        self, bus: EventBus, kept: Callable[[], set[str]] | None = None, seconds: float = POLL_SECONDS
    ) -> None:
        # Its own thread, at a lower priority: a first read of long logs is mostly JSON parsing.
        reading = ThreadPoolExecutor(1, thread_name_prefix="token-usage", initializer=_lower_priority)
        loop = self._loop = asyncio.get_running_loop()
        try:
            if kept is not None:
                try:
                    await loop.run_in_executor(reading, lambda: self.sweep(kept()))
                except Exception:
                    logger.exception("token usage: the sweep at start failed")
            while True:
                try:
                    if await loop.run_in_executor(reading, self.poll):
                        bus.publish("sessions", None)
                except Exception:
                    logger.exception("token usage poll failed")
                try:
                    await asyncio.wait_for(
                        self._woken.wait(), min(seconds, CATCH_UP_SECONDS) if self.behind else seconds
                    )
                    await asyncio.sleep(WOKEN_SECONDS)
                except TimeoutError:
                    pass
                self._woken.clear()
        finally:
            self._loop = None
            reading.shutdown(wait=False, cancel_futures=True)
