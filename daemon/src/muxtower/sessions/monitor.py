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

from muxtower.agents.account_models import AccountBinding
from muxtower.agents.home import AgentHome
from muxtower.agents.processes import AgentProcesses
from muxtower.hooks.events import apply_event
from muxtower.hooks.file_events import FILE_HOOKS, TRANSCRIPT, FileEvent, read_events
from muxtower.infra.bus import EventBus
from muxtower.infra.pane_reads import process_snapshot
from muxtower.infra.procfs import one_parent_table
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState, Queue
from muxtower.runtimes.spec import Classification, Runtime
from muxtower.sessions.live import LiveSession, ScreenState
from muxtower.sessions.names import AGENT, SET_IN_AGENT
from muxtower.sessions.naming import seen as seen_name
from muxtower.sessions.ports import (
    ClaudeProcessPort,
    GoalLookup,
    PaneAgentLookup,
    PaneThreads,
    ScopedProcesses,
    SessionRecord,
    SessionSource,
)
from muxtower.sessions.reconcile import Reconciler
from muxtower.sessions.service import SessionService
from muxtower.sessions.transcript_cwd import TranscriptCwds
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS, agent_id_of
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
        self._skipped: dict[tuple[str, str, int, str, str], float] = {}  # mxt- panes left alone: when
        self._deferred = set()
        self.input_lock = lambda _: threading.Lock()  # wired to the archive lock by the app
        self._protected: set[tuple[str, str, int]] = set()  # launched panes with `remain-on-exit failed` set
        self._loop: asyncio.AbstractEventLoop | None = None
        self._woken: asyncio.Event | None = None
        self._sessions_changed = threading.Event()
        # Set by the app: what runs after each tick (messages held for a prompt go in, typed ones checked as sent).
        self.after_tick: list[Callable[[], None]] = []
        self.model_logged: Callable[[], None] = lambda: None  # set by the app: a log has a new choice of model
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
    def viewed(self, session_id: str) -> bool:
        return session_id in self._viewers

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

    def _reader(
        self, record: SessionRecord, pid: int
    ) -> tuple[ClaudeProcessPort | None, ScopedProcesses | None, AgentHome | None, AccountBinding | None]:
        """Use the same account and process plugin for capture and for a last check before input."""
        processes = self.processes
        scoped = processes.scoped.get(record.runtime) if isinstance(processes, AgentProcesses) else None
        if scoped:
            processes = scoped
        account = record.account
        home = None
        if readers := self.service.account_readers:
            if account is None and pid and record.source == SessionSource.ADOPTED:
                if runtime := self.service.runtime_of(record):
                    home, account = readers.adopted(runtime.config, pid)
            if account is not None:
                home = AgentHome(account.runtime, account.root)
                processes = readers.processes(home)
            elif home is not None:
                processes = None
        if scoped and (account is not None or home is not None or not scoped.matches_home(record.launch_home)):
            processes = None
        return processes, scoped, home, account

    def _pane(self, record: SessionRecord) -> PaneInfo | None:
        """Blocking. The session's own pane as tmux reports it now; None when it is gone or another one."""
        pane = self.service.tmux.pane_info(record.pane)
        if (
            not pane
            or pane.dead
            or (record.server_id and record.server_id != pane.server_id)
            or (record.source == SessionSource.LAUNCHED and pane.session_id != record.id)
        ):
            return None
        return pane

    def guarded(self, record: SessionRecord) -> bool:
        """Blocking. Check the actual pane just before a screen-derived key, outside any cached observation."""
        svc = self.service
        kind = TRANSCRIPT_FORMATS.get(svc.transcript_key(record.runtime) or "")
        if not kind or not kind.identify:
            return False
        live = svc.live_of(record.id)
        if live.shared:
            return True
        pane = self._pane(record)
        if pane is None:
            return True
        # An unreadable identity cannot retire a saved guard. Leave it pending for a valid sample.
        if live.adopted_guard and (not pane.pid or not record.server_id):
            return True
        # A home no reader covers (adopted, unconfigured or relative) is never read: only a saved guard applies.
        reader, _, _, _ = self._reader(record, pane.pid)
        with process_snapshot():
            side = bool(pane.pid and isinstance(reader, PaneThreads) and reader.open_threads(pane.pid)[1])
        with live.writing:
            if svc.live.get(record.id) is not live:
                return True
            if svc.observe_threads(record, live, pane, side):
                svc.refresh(record, live, svc.effective(record).state)
                self.sessions_changed()
            return live.shared

    def only_open(self, record: SessionRecord, thread: str) -> tuple[bool | None, int]:
        """Blocking, outside the writer lock. `PaneThreads.only_root` for the pane's agent, read now through the
        reader capture uses for its account (None when the pane is gone or another one), and the session's
        conflict evidence revision taken just before the read."""
        live = self.service.live_of(record.id)
        pane = self._pane(record)
        if pane is None or not pane.pid:
            return None, live.evidence
        reader, _, _, _ = self._reader(record, pane.pid)
        if not isinstance(reader, PaneThreads):
            return None, live.evidence
        evidence = live.evidence
        return reader.only_root(pane.pid, thread), evidence

    def tick(self) -> TickResult:
        """Blocking: runs tmux. Called from a worker thread by run_loop."""
        started = time.perf_counter()
        result = TickResult(sessions_changed=self.reconcile())
        now = time.monotonic()
        with one_parent_table():  # not around `after_tick`: its checks before input read the processes afresh
            slowest = self._look(result, now, time.time())

        live_transcripts = {t for live in self.service.live.values() if (t := live.transcript)}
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

    def _look(self, result: TickResult, now: float, wall: float) -> tuple[str, str, float] | None:
        """Each session's pane read and classified, what changed noted in `result`; the slowest screen rule."""
        svc = self.service
        slowest: tuple[str, str, float] | None = None
        for record in svc.repo.list():
            if record.interrupted_at or record.id in self._deferred:
                continue
            pane = self._panes.get((record.pane.socket, record.pane.pane_id))
            runtime = svc.runtime_of(record)
            local = runtime is not None and runtime.config.hooks in FILE_HOOKS
            if not local and self._unchanged(record.id, pane, now):
                continue
            text = svc.tmux.capture(record.pane)
            if text is None:
                continue  # gone; the next reconcile drops it
            live = svc.live_of(record.id)
            offset = live.event_offset
            prior_hint = live.hook_transcript
            events: list[FileEvent] = []
            if local:
                metadata = (
                    record.source == SessionSource.LAUNCHED and record.account is None and record.launch_home is None
                )
                offset, events = read_events(svc.hook_files / f"{record.id}.events", offset, metadata=metadata)
                events = [e for e in events if not svc.helper_transcript(record, e.transcript_path)]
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
            background_tasks = runtime.background_tasks_of(text) if runtime and not live.shared else []
            # While a BUSY hook is active and the terminal text keeps changing (streaming output with no
            # explicit idle/working rule matched), refresh `since` so `busy_stale_seconds` never expires
            # mid-stream. Dropping background tasks onto an idle screen is not streaming output.
            streaming_output = (
                same_state
                and previous is not None
                and previous.text != text
                and classification.rule is None
                and live.hook is not None
                and live.hook.state == AgentState.BUSY
                and not (live.background_tasks and not background_tasks)
            )
            since = (
                previous.since
                if same_state and previous is not None and not back_to_back and not streaming_output
                else now
            )
            if previous is None and classification.rule is None and pane and pane.activity:
                since = now - max(0.0, wall - pane.activity)
            ansi = None
            wanted = self._viewers.get(record.id)
            if wanted:
                ansi = svc.tmux.capture(record.pane, ansi=True, history=max(wanted))
            pid = pane.pid if pane else 0
            processes, scoped, home, account = self._reader(record, pid)
            if account is not None and record.account is None:
                record.account = account
                svc.repo.upsert(record)
                result.sessions_changed = True
            lookup = processes if isinstance(processes, PaneAgentLookup) else None
            key = svc.transcript_key(record.runtime)
            kind = TRANSCRIPT_FORMATS.get(key or "")
            mains: tuple[str, ...] = ()
            side = False
            with process_snapshot():
                remote_id = processes.remote_id(pid, text) if home is None and processes and pid else None
                named = processes.transcript(pid, text) if processes and pid else None
                title = processes.name(pid, text) if processes and pid else None
                origin = lookup.name_origin(pid, text) if lookup and pid and title else None
                in_background = bool(lookup and pid and lookup.moved(pid, text))
                if pid and kind and kind.identify and isinstance(processes, PaneThreads):
                    mains, side = processes.open_threads(pid)
                # Only for a conflict already shown, read strictly; its revisions first, so a change since voids it.
                sample, main = ((live.revision, live.evidence), live.main_thread) if live.conflict else (None, None)
                alone = bool(
                    sample is not None and main and pid and isinstance(processes, PaneThreads)
                    and processes.only_root(pid, main)
                )  # fmt: skip
                accept = scoped.accepts_hint(pid) if scoped and processes and prior_hint else False
            # Commit the screen and file cursor together. A hook writer never stalls the loop,
            # and a deferred pane is captured again even if its window has gone quiet.
            if not live.writing.acquire(blocking=False):
                self._captured.pop(record.id, None)
                continue
            try:
                if live.attached_id and live.attached_id == record.agent_id:
                    svc.discard_attachment(record, live)
                    result.sessions_changed = True
                if pane and (side or live.adopted_guard) and svc.observe_threads(record, live, pane, side):
                    result.sessions_changed = True
                if alone and live.conflict and ((live.revision, live.evidence), live.main_thread) == (sample, main):
                    svc.resolve_conflict(record, live)  # the main alone open, read since the last change
                    result.sessions_changed = True
                before = svc.effective(record)
                activity = 0.0
                # An HTTP report can arrive between the file read and taking the writer lock.
                newer_hint = live.hook_transcript != prior_hint
                state_event = False
                for event in events:
                    if event.hook_event_name == TRANSCRIPT:
                        if event.transcript_path:
                            live.remembered_transcript = event.transcript_path
                        if not newer_hint:
                            live.hook_transcript = event.transcript_path
                        continue  # Metadata alone must never replay an action or move a session.
                    state_event = True
                    if event.transcript_path:
                        live.hook_transcript = event.transcript_path
                    live.hook = apply_event(live.hook, event)
                    if event.hook_event_name != "SessionStart" and event.written:
                        activity = max(activity, event.written)
                if state_event and live.hook:
                    at = datetime.fromtimestamp(activity, UTC) if activity else None
                    if at and at <= (record.activity_at or record.created_at):
                        at = None
                    svc.repo.save_hook_state(record.id, live.hook.dump(), at)
                    if live.hook.state == AgentState.BUSY and record.interrupted_busy:
                        svc.repo.set_interrupted_busy(record.id, False)
                    if at and (live.updated_at is None or at > live.updated_at):
                        live.advance(at)
                        # A later tool event can move a busy session without changing its state.
                        result.sessions_changed = True
                live.event_offset = offset
                self._captured[record.id] = (wall, now)
                if ansi is not None and (previous is None or previous.ansi != ansi):
                    result.screens[record.id] = ansi
                if live.shared:
                    classification = Classification(AgentState.UNKNOWN, None)
                shown = classification.box_shown
                box_since = None
                if shown:
                    kept = previous is not None and previous.classification.box_shown and previous.box_since is not None
                    box_since = previous.box_since if kept and previous is not None else now
                live.screen = ScreenState(
                    classification, text, since, ansi, dialog_authoritative=local, box_since=box_since
                )
                if background_tasks != live.background_tasks:
                    live.background_tasks, result.sessions_changed = background_tasks, True
                if runtime and not live.shared and self._model_shown(live, runtime, text, wall):
                    result.sessions_changed = True

                if classification.state == AgentState.NEEDS_ANSWER and (
                    classification.above_prompt or not classification.detail or classification.menu is None
                ):
                    live.async_questions = self.async_questions.latest(live.transcript) if live.transcript else None
                else:
                    live.async_questions = None
                    live.dismissed_async_question_id = None
                entered = svc.refresh(record, live, before.state)
                after = live.effective
                # First capture, redraws and changes of evidence alone are not turn activity.
                # A real screen transition can be the only signal for a pane without hooks.
                if (
                    previous is not None
                    and previous.classification.state != classification.state
                    and after is not None
                    and after.state == classification.state
                    and after.state != before.state
                    and AgentState.UNKNOWN not in (before.state, after.state)
                    and not state_event
                ):
                    at = datetime.fromtimestamp(wall, UTC)
                    svc.repo.screen_activity(record.id, at)
                    live.advance(at)
            finally:
                live.writing.release()
            if after != before:
                result.sessions_changed = True
            if entered:
                result.attention.append(record.id)
            if runtime is not None and self._suggest(record, live, runtime, classification, text, ansi):
                result.sessions_changed = True
            queue = runtime.queue_of(text) if runtime and not live.shared else Queue.NONE
            if queue != live.queue:
                live.queue, result.sessions_changed = queue, True
            hint = hook_transcript = live.hook_transcript
            if scoped and hook_transcript and hook_transcript == prior_hint and not accept:
                # Supersede an old hint without clearing a concurrent hook writer's new one.
                if accept is False and live.writing.acquire(blocking=False):
                    try:
                        if live.hook_transcript == hook_transcript:
                            live.hook_transcript = None
                    finally:
                        live.writing.release()
                hook_transcript = None
            if hook_transcript and kind and kind.public:
                if account is not None or not kind.public(hook_transcript):
                    hook_transcript = None  # its public file may still be on the way
            if home is not None:
                if named and not home.contains(named):
                    named = None
                if hook_transcript and (account is None or not home.contains(hook_transcript)):
                    hook_transcript = None
            if hook_transcript and live.main_thread and kind and kind.identify and record.launch_home:
                if isinstance(processes, PaneThreads):
                    main = processes.main_hint(record.launch_home, hook_transcript)
                else:
                    identity = kind.identify(record.launch_home, hook_transcript)
                    main = identity[0] if identity and not identity[1] else None
                if main != live.main_thread:
                    hook_transcript = None
            elif svc.helper_transcript(record, hook_transcript):
                with live.writing:
                    if live.hook_transcript == hook_transcript:
                        live.hook_transcript = None
                hook_transcript = None
            if live.main_thread and hint != live.hook_transcript:
                self._captured.pop(record.id, None)
                continue
            if live.main_thread:
                # A verified root survives restart even when its hook path does not.
                # An older standalone rollout can still be open after /new or resume.
                if agent_id_of(named, key) != live.main_thread:
                    named = next((path for path in mains if agent_id_of(path, key) == live.main_thread), None)
                    title, origin, remote_id = None, None, None
                if agent_id_of(hook_transcript, key) != live.main_thread:
                    hook_transcript = None
            # A fork may open its source while copying it. Filter both candidates before comparing
            # mtimes: another turn in the parent must never win over the branch's own transcript.
            if source := record.fork_source_id:
                if agent_id_of(hook_transcript, key) == source:
                    hook_transcript = None
                if agent_id_of(named, key) == source:
                    named = next((path for path in mains if agent_id_of(path, key) != source), None)
                    title, origin, remote_id = None, None, None
                if remote_id == source:
                    remote_id = None
            transcript = newest(hook_transcript, named)
            goal, timer = runtime.footer_status(text) if runtime and not live.shared else (None, None)
            if transcript and not live.conflict and isinstance(processes, GoalLookup):
                goal = processes.goal_for(transcript) or goal
            if (goal, timer) != (live.goal, live.timer):
                live.goal, live.timer = goal, timer
                result.sessions_changed = True
            if transcript != live.transcript and named and transcript != named:
                logger.info("session %s: following %s, written to since %s", record.id, transcript, named)
            if origin != live.title_origin:
                live.title_origin = origin
                result.sessions_changed = True
            if title and svc.names and title != live.title:
                svc.names.note(record.id, title, SET_IN_AGENT if origin and origin.source == "user" else AGENT)
            if seen_name(record, title, origin, datetime.now(UTC)):  # a new name set there, not a restored one
                svc.repo.upsert(record)
                result.sessions_changed = True
            alt_screen, attached = bool(pane and pane.alternate), bool(pane and pane.attached)
            if live.main_thread:
                svc.remember_agent(record, live.main_thread)
            elif transcript in mains and (agent := agent_id_of(transcript, key)):
                svc.remember_agent(record, agent)
            elif transcript:
                svc.know_agent(record, transcript)
            if (works_in := self.cwds.latest(transcript, key) if transcript else None) != live.works_in:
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
                prev_transcript = live.transcript
                live.remote_id, live.transcript, live.title, live.alt_screen, live.attached, live.in_background = seen
                result.sessions_changed = True
                if (
                    transcript
                    and transcript != prev_transcript
                    and classification.state == AgentState.NEEDS_ANSWER
                    and (classification.above_prompt or not classification.detail or classification.menu is None)
                ):
                    batch = self.async_questions.latest(transcript)
                    if batch != live.async_questions:
                        live.async_questions = batch
                        if live.writing.acquire(blocking=False):
                            try:
                                svc.refresh(record, live, live.effective.state if live.effective else before.state)
                            finally:
                                live.writing.release()
        return slowest

    def _model_shown(self, live: LiveSession, runtime: Runtime, text: str, wall: float) -> bool:
        """Notes the model and effort the screen shows; whether either is news."""
        if (shown := runtime.model_shown_of(text)) is None:
            return False
        if shown.logged != live.model_logged:
            live.model_logged = shown.logged
            if shown.logged:
                self.model_logged()
        at, changed = datetime.fromtimestamp(wall, UTC), False
        if shown.model is not None:
            changed = live.model_shown is None or live.model_shown[0] != shown.model
            live.model_shown = shown.model, at
        if shown.effort is not None:
            changed |= live.effort_shown is None or live.effort_shown[0] != shown.effort
            live.effort_shown = shown.effort, at
        return changed

    def _suggest(self, record: Any, live: Any, runtime: Any, c: Classification, text: str, ansi: str | None) -> bool:
        """The prompt its agent suggests, while it waits at its prompt: the input line's text, read in colour
        once per text (typed text is drawn plain). True when it changed."""
        line = (
            runtime.suggestion_line_of(text)
            if not live.shared and c.state in (AgentState.IDLE, AgentState.UNKNOWN)
            else None
        )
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
