"""The one capture loop. Every tick it reconciles the registry with tmux (drops sessions whose pane is
gone, adopts agents found running elsewhere), captures each pane once, classifies it, and reports what
changed. Every consumer (API, stream, push, auto-approve) reads the results instead of calling tmux."""

import asyncio
import logging
import os
import threading
import time
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from muxtower.agents.home import AgentHome
from muxtower.hooks.events import apply_event
from muxtower.hooks.file_events import FILE_HOOKS, read_events
from muxtower.infra.bus import EventBus
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState, Queue
from muxtower.runtimes.spec import Classification
from muxtower.sessions.live import ScreenState
from muxtower.sessions.merged import deeper
from muxtower.sessions.names import AGENT, SET_IN_AGENT
from muxtower.sessions.naming import seen as seen_name
from muxtower.sessions.ports import ClaudeProcessPort, PaneAgentLookup, SessionSource
from muxtower.sessions.reconcile import Reconciler
from muxtower.sessions.service import SessionService, is_activity_hook
from muxtower.sessions.transcript_cwd import TranscriptCwds
from muxtower.sessions.transcript_questions import TranscriptQuestions
from muxtower.terminal.patches import ScreenFeed
from muxtower.terminal.ports import PaneInfo

logger = logging.getLogger("muxtower.monitor")

WAKE_SETTLE = 0.04  # seconds: keys typed in a row arrive within this, and are captured together
MIN_GAP = 0.1  # seconds between ticks, however often hooks or input wake the loop
TIMINGS_KEPT = 120  # ticks whose timing is kept (a couple of minutes)
REREAD_SECONDS = 5.0  # a pane with no output since is still read this often
TICK_TIMEOUT = 30.0  # seconds a tick may take before that is logged (it goes on; no other starts meanwhile)


@dataclass
class TickResult:
    sessions_changed: bool = False
    screens: dict[str, str] = field(default_factory=dict)  # session id -> new ansi screen
    attention: list[str] = field(default_factory=list)  # session ids that entered an attention state


def newest(*paths: str | None) -> str | None:
    """The transcript written to last, of those that exist: the one its hooks name (where Claude Code
    writes now) and the one its process file names, which can be left behind."""
    found = []
    for path in filter(None, paths):
        try:
            found.append((os.path.getmtime(path), path))
        except OSError:
            continue
    return max(found)[1] if found else None


@dataclass(frozen=True)
class TickTiming:
    """One tick: how long it took, and the screen rule that took longest (session, rule, seconds)."""

    at: float  # monotonic
    seconds: float
    slowest: tuple[str, str, float] | None


class Monitor(Reconciler):
    def __init__(self, service: SessionService, processes: ClaudeProcessPort | None = None) -> None:
        self.service = service
        self.processes = processes
        self._panes: dict[tuple[str, str], PaneInfo] = {}  # (socket, pane id) -> as last listed
        self._viewers: dict[str, list[int]] = defaultdict(list)  # session id -> history lines wanted
        self.timings: deque[TickTiming] = deque(maxlen=TIMINGS_KEPT)  # the latest ticks, for `usage/`
        self._captured: dict[str, tuple[float, float]] = {}  # session id -> when last read (wall, monotonic)
        self._seen_servers: dict[str, str] = {}  # socket -> the tmux server seen alive there this run
        self._not_ours: dict[tuple[str, str, int], tuple[float, bool]] = {}  # mxt- panes skipped: (when, leave_alone)
        self._protected: set[tuple[str, str, int]] = set()  # launched panes with `remain-on-exit failed` set
        self._loop: asyncio.AbstractEventLoop | None = None
        self._woken: asyncio.Event | None = None
        self._sessions_changed = threading.Event()
        # Set by the app: what runs after each tick (messages held for a prompt go in, typed ones checked as sent).
        self.after_tick: list[Callable[[], None]] = []
        self.screen_feed = ScreenFeed()  # shared with the hub's node screens (app.py)
        self.cwds = TranscriptCwds()  # where each agent works now, read once per version of its transcript
        self.async_questions = TranscriptQuestions()  # queued async questions read once per transcript version

    @property
    def looping(self) -> bool:
        """Whether its loop runs (`run_loop`): the checks after each tick (`terminal/submit.py`) come only then."""
        return self._loop is not None

    def wake(self) -> None:
        """From any thread: look again soon instead of at the next interval (input was just sent, a hook
        said the state changed), so what was typed shows at once."""
        if self._loop is not None and self._woken is not None:
            self._loop.call_soon_threadsafe(self._woken.set)

    def sessions_changed(self) -> None:
        self._sessions_changed.set()
        self.wake()

    # Viewers (open terminal views) make the loop also capture colors + scrollback for that session.
    def add_viewer(self, session_id: str, history: int) -> None:
        self._viewers[session_id].append(history)

    def remove_viewer(self, session_id: str, history: int) -> None:
        wanted = self._viewers.get(session_id)
        if wanted and history in wanted:
            wanted.remove(history)
        if not wanted:
            self._viewers.pop(session_id, None)

    def screen(self, session_id: str) -> ScreenState | None:
        live = self.service.live.get(session_id)
        return live.screen if live else None

    # --- capture -------------------------------------------------------------------------------

    def _unchanged(self, session_id: str, pane: PaneInfo | None, now: float) -> bool:
        """Nothing to read again: tmux says its window had no output since before the last capture (it counts
        whole seconds, so output in that same second is read), nobody watches it, and it was read lately.
        Keep polling while an on-screen dialog is temporarily overruled by a recent BUSY hook so it surfaces
        as soon as the grace period expires."""
        captured = self._captured.get(session_id)
        if captured is None or pane is None or not pane.activity or session_id in self._viewers:
            return False
        live = self.service.live.get(session_id)
        if (
            live is not None
            and live.screen is not None
            and live.screen.classification.state in APPROVABLE_STATES
            and live.effective is not None
            and live.effective.state != live.screen.classification.state
        ):
            return False
        wall, at = captured
        return pane.activity < int(wall) and now - at < REREAD_SECONDS

    def tick(self) -> TickResult:
        """Blocking: runs tmux. Called from a worker thread by run_loop."""
        svc = self.service
        started = time.perf_counter()
        slowest: tuple[str, str, float] | None = None
        result = TickResult(sessions_changed=self.reconcile())
        now = time.monotonic()
        wall = time.time()
        for record in svc.repo.list():
            if record.interrupted_at:
                continue
            pane = self._panes.get((record.pane.socket, record.pane.pane_id))
            runtime = svc.runtime_of(record)
            local = runtime is not None and runtime.config.hooks in FILE_HOOKS
            if not local and self._unchanged(record.id, pane, now):
                continue
            text = svc.tmux.capture(record.pane)
            if text is None:
                continue  # gone; the next reconcile drops it
            self._captured[record.id] = (wall, now)
            live = svc.live_of(record.id)
            first_sight = live.screen is None
            before = svc.effective(record)

            if local:
                live.event_offset, events = read_events(svc.hook_files / f"{record.id}.events", live.event_offset)
                any_active = False
                for event in events:
                    if svc.helper_transcript(record, event.transcript_path):
                        continue
                    if event.transcript_path:
                        live.hook_transcript = event.transcript_path
                    live.hook = apply_event(live.hook, event)
                    if is_activity_hook(event):
                        any_active = True
                if events and live.hook:
                    svc.repo.save_hook_state(record.id, live.hook.dump())
                    if any_active:
                        svc.note_activity(record.id)
                    if live.hook.state == AgentState.BUSY and record.interrupted_busy:
                        record.interrupted_busy = False
                        svc.repo.set_interrupted_busy(record.id, False)
            classification = runtime.classify(text) if runtime else Classification(AgentState.UNKNOWN, None)
            if classification.slowest and (slowest is None or classification.slowest[1] > slowest[2]):
                slowest = (record.id, classification.slowest[0], classification.slowest[1])
            previous = live.screen
            same_state = previous is not None and previous.classification.state == classification.state
            back_to_back = (
                same_state
                and previous is not None
                and classification.state in APPROVABLE_STATES
                and previous.text != text
                and live.hook is not None
                and live.hook.state == AgentState.BUSY
                and live.hook.at >= previous.since
            )
            if first_sight and classification.rule is None and pane and pane.activity:
                since = now - max(0.0, wall - pane.activity)
            else:
                since = previous.since if same_state and previous is not None and not back_to_back else now
            ansi = None
            wanted = self._viewers.get(record.id)
            if wanted:
                ansi = svc.tmux.capture(record.pane, ansi=True, history=max(wanted))
                if ansi is not None and (previous is None or previous.ansi != ansi):
                    result.screens[record.id] = ansi
            live.screen = ScreenState(classification, text, since, ansi, dialog_authoritative=local)
            if runtime is not None and self._suggest(record, live, runtime, classification, text, ansi):
                result.sessions_changed = True
            queue = runtime.queue_of(text) if runtime else Queue.NONE
            if queue != live.queue:
                live.queue, result.sessions_changed = queue, True
            background_tasks = runtime.background_tasks_of(text) if runtime else []
            if background_tasks != live.background_tasks:
                live.background_tasks, result.sessions_changed = background_tasks, True
            pid = pane.pid if pane else 0
            processes = self.processes
            account = record.account
            home = None
            if readers := svc.account_readers:
                if account is None and runtime and pid and record.source == SessionSource.ADOPTED:
                    home, account = readers.adopted(runtime.config, pid)
                    if account is not None:
                        record.account = account
                        svc.repo.upsert(record)
                        result.sessions_changed = True
                if account is not None:
                    home = AgentHome(account.runtime, account.root)
                    processes = readers.processes(home)
                elif home is not None:
                    processes = None
            lookup = processes if isinstance(processes, PaneAgentLookup) else None
            remote_id = processes.remote_id(pid, text) if home is None and processes and pid else None
            named = processes.transcript(pid, text) if processes and pid else None
            hook_transcript = live.hook_transcript
            if home is not None:
                if named and not home.contains(named):
                    named = None
                if hook_transcript and (account is None or not home.contains(hook_transcript)):
                    hook_transcript = None
            if svc.helper_transcript(record, hook_transcript):
                live.hook_transcript = hook_transcript = None
            transcript = newest(hook_transcript, named)
            if transcript != live.transcript and named and transcript != named:
                logger.info("session %s: following %s, written to since %s", record.id, transcript, named)
            title = processes.name(pid, text) if processes and pid else None
            origin = lookup.name_origin(pid, text) if lookup and pid and title else None
            if origin != live.title_origin:
                live.title_origin = origin
                result.sessions_changed = True
            if title and svc.names and title != live.title:
                svc.names.note(record.id, title, SET_IN_AGENT if origin and origin.source == "user" else AGENT)
            if seen_name(record, title, origin, datetime.now(UTC)):  # a new name set there, not a restored one
                svc.repo.upsert(record)
                result.sessions_changed = True
            alt_screen, attached = bool(pane and pane.alternate), bool(pane and pane.attached)
            in_background = bool(lookup and pid and lookup.moved(pid, text))
            if transcript:
                svc.know_agent(record, transcript)
            base_cwd = live.hook_cwd or record.cwd
            transcript_cwd = self.cwds.latest(transcript, base_cwd) if transcript else None
            pane_cwd = pane.cwd if pane and pane.cwd else None
            works_in = (
                transcript_cwd
                or (live.hook_cwd if live.hook_cwd and deeper(record.cwd, live.hook_cwd) else None)
                or (pane_cwd if pane_cwd and deeper(record.cwd, pane_cwd) else None)
            )
            if works_in != live.works_in:
                live.works_in, result.sessions_changed = works_in, True
            if remote_id and remote_id != live.remote_id:  # a new bridge (a restart, a resume): the old ones stay its
                svc.repo.note_remote_ids(record.id, [remote_id, *(lookup.former_remote_ids(pid) if lookup else ())])
            seen = (remote_id, transcript, title, alt_screen, attached, in_background)
            if seen != (
                live.remote_id,
                live.transcript,
                live.title,
                live.alt_screen,
                live.attached,
                live.in_background,
            ):
                live.remote_id, live.transcript, live.title, live.alt_screen, live.attached, live.in_background = seen
                result.sessions_changed = True

            if classification.state == AgentState.NEEDS_ANSWER and (
                classification.above_prompt or not classification.detail or classification.menu is None
            ):
                live.async_questions = self.async_questions.latest(live.transcript) if live.transcript else None
            else:
                live.async_questions = None
                live.dismissed_async_question_id = None

            entered = svc.refresh(record, live, before.state, initial=first_sight)
            if (
                first_sight
                and live.hook is None
                and record.last_active_at is None
                and record.source == SessionSource.ADOPTED
                and pane
                and pane.activity
            ):
                # Without hooks or prior recorded activity (a newly adopted pane), the window's last output is
                # the best guess at when it was last active.
                svc.note_activity(record.id, datetime.fromtimestamp(pane.activity, UTC))
            after = live.effective
            if after != before:
                result.sessions_changed = True
            if entered:
                result.attention.append(record.id)
        live_transcripts = {t for live in svc.live.values() if (t := live.transcript)}
        self.cwds.forget(live_transcripts)
        self.async_questions.forget(live_transcripts)
        self.timings.append(TickTiming(now, time.perf_counter() - started, slowest))
        for then in self.after_tick:
            try:
                then()
            except Exception:
                logger.exception("after a tick: %r failed", then)
        if self._sessions_changed.is_set():
            self._sessions_changed.clear()
            result.sessions_changed = True
        return result

    def _suggest(self, record: Any, live: Any, runtime: Any, c: Classification, text: str, ansi: str | None) -> bool:
        """The prompt its agent suggests, while it waits at its prompt: the input line's text, read in colour
        once per text (typed text is drawn plain). True when it changed."""
        line = runtime.suggestion_line_of(text) if c.state in (AgentState.IDLE, AgentState.UNKNOWN) else None
        if line is None:
            changed = live.suggestion is not None
            live.suggestion = live.suggestion_seen = None
            return changed
        if line == live.suggestion_seen:
            return False
        live.suggestion_seen = line
        coloured = ansi if ansi is not None else self.service.tmux.capture(record.pane, ansi=True)
        found = runtime.suggestion_of(coloured) if coloured else None
        changed = found != live.suggestion
        live.suggestion = found
        return bool(changed)

    async def run_loop(self, bus: EventBus, interval: float) -> None:
        """A tick every `interval`, or soon after `wake`: keys typed in a row are taken together (after
        WAKE_SETTLE), and ticks stay MIN_GAP apart however often something wakes it."""
        logger.info("monitor loop started (every %ss)", interval)
        self._loop, self._woken = asyncio.get_running_loop(), asyncio.Event()
        running: asyncio.Future[TickResult] | None = None
        while True:
            self._woken.clear()  # a wake during this tick asks for another
            started = time.monotonic()
            if running is None or running.done():
                running = asyncio.ensure_future(asyncio.to_thread(self.tick))
            try:
                # Shielded: a tick that overruns goes on in its thread, and the next one waits for it rather
                # than starting beside it (slow tmux would otherwise pile ticks up in the shared thread pool).
                result = await asyncio.wait_for(asyncio.shield(running), timeout=TICK_TIMEOUT)
            except TimeoutError:
                logger.warning("monitor tick still running after %ss", TICK_TIMEOUT)
            except Exception:
                logger.exception("monitor tick failed")
            else:
                if result.sessions_changed:
                    bus.publish("sessions", None)
                for session_id, ansi in result.screens.items():
                    self.screen_feed.publish(bus, session_id, ansi)  # numbered, with its patch (`patches.py`)
                for session_id in result.attention:
                    bus.publish(f"attention:{session_id}", None)
            try:
                await asyncio.wait_for(self._woken.wait(), max(0.0, interval - (time.monotonic() - started)))
            except TimeoutError:
                continue
            await asyncio.sleep(max(WAKE_SETTLE, MIN_GAP - (time.monotonic() - started)))
