"""Live (in-memory) state per session and the rule that merges hook events with screen rules.

Hooks are precise but only say what happened; the screen says what is true now. A hook's attention
state wins until a later hook, or the screen, proves it is over: the agent is visibly busy again, or its input box
has been back at the bottom, with no dialog on screen, for STALE_HOOK_SECONDS (e.g. the user answered at the
keyboard and no later hook fired). A screen whose rules see no dialog, but no input box either, proves nothing (a
dialog the rules do not know): the prompt stands, for at most the runtime's `busy_stale_hidden_seconds`. For a
runtime that names no input box, no dialog on screen for STALE_HOOK_SECONDS is enough, as before. A hook's
"busy" is believed until the screen has shown nothing at work, and the agent's input box, for the runtime's
`busy_stale_seconds`; without the box, for its longer `busy_stale_hidden_seconds`.

A live link to the agent's own server (`linked`: `sources/linked.py`) is authoritative: while it is up, its state
and its pending request are the session's, and none of the above applies (no stale "busy", no screen dialog over
it); the screen is still read for the terminal view. While it is down the rules above apply as for any pane."""

import json
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime

from muxtower.runtimes.models import (
    APPROVABLE_STATES,
    ATTENTION_STATES,
    DIALOG,
    PANEL,
    AgentState,
    Option,
    PendingQuestion,
    Queue,
)
from muxtower.runtimes.spec import Classification
from muxtower.sessions.models import PendingAction, StateSource
from muxtower.sessions.naming import AgentName
from muxtower.sessions.transcript_questions import ASYNC_TOOL_NAME, TranscriptQuestionBatch

STALE_HOOK_SECONDS = 10.0
ERROR_GRACE_SECONDS = 5.0  # a hook this long after the screen showed an error says the agent went on
# A BUSY hook briefly overrules an on-screen dialog (redraw lag right after approval); if the dialog is
# still sitting on screen past this with no newer hook, believe the screen (handles parallel tool calls,
# subagent hooks, and runtimes without a PermissionRequest hook).
BUSY_DIALOG_GRACE_SECONDS = 2.0


@dataclass
class HookState:
    state: AgentState
    at: float  # monotonic
    tool_name: str | None = None
    detail: str | None = None
    last_message: str | None = None
    replied_at: float | None = None  # epoch seconds: when the turn that said `last_message` ended
    questions: list[PendingQuestion] = field(default_factory=list)  # a multiple-choice prompt's
    options: list[Option] = field(default_factory=list)  # a linked server's ways to answer its request
    request_id: str | None = None  # a linked server's id of the request it waits on
    interrupted: bool = False  # idle because the owner stopped the turn (a linked server said so): no "finished"
    background: bool = False  # paused waiting on non-daemon background tasks or subagents

    main_thread: str | None = None
    multiple_threads: bool = False
    launch: str | None = None
    pending_start: tuple[str, str] | None = None  # a verified launch's /new whose first record was not complete
    conflict: str | None = None  # `LiveSession.conflict`, kept for the same launch

    def dump(self) -> str:
        """JSON for storage; the wall-clock time is stored so the hook's true age survives a restart."""
        age = max(0.0, time.monotonic() - self.at)
        data: dict[str, object] = {
            "state": self.state.value, "age": age, "wall": time.time() - age,
            "tool_name": self.tool_name, "detail": self.detail, "last_message": self.last_message,
            "replied_at": self.replied_at,
            "questions": [q.model_dump() for q in self.questions], "interrupted": self.interrupted,
            "options": [o.model_dump() for o in self.options], "request_id": self.request_id,
            "background": self.background,
        }  # fmt: skip
        if self.launch:
            data.update(launch=self.launch, main_thread=self.main_thread, multiple_threads=self.multiple_threads,
                        pending_start=list(self.pending_start) if self.pending_start else None,
                        conflict=self.conflict)  # fmt: skip
        return json.dumps(data, ensure_ascii=False)

    @classmethod
    def load(cls, raw: str) -> "HookState":
        data = json.loads(raw)
        wall = data.get("wall")
        age = max(0.0, time.time() - float(wall)) if wall is not None else float(data.get("age", 0))
        return cls(
            state=AgentState(data["state"]),
            at=time.monotonic() - age,
            tool_name=data.get("tool_name"),
            detail=data.get("detail"),
            last_message=data.get("last_message"),
            replied_at=data.get("replied_at"),
            questions=[PendingQuestion.model_validate(q) for q in data.get("questions") or []],
            interrupted=bool(data.get("interrupted")),
            options=[Option.model_validate(o) for o in data.get("options") or []],
            request_id=data.get("request_id"),
            launch=data.get("launch"),
            main_thread=data.get("main_thread"),
            multiple_threads=data.get("multiple_threads", False),
            pending_start=_pair(data.get("pending_start")),
            conflict=data["conflict"] if isinstance(data.get("conflict"), str) else None,
            background=bool(data.get("background", False)),
        )


def _pair(value: object) -> tuple[str, str] | None:
    if isinstance(value, list) and len(value) == 2 and all(isinstance(v, str) for v in value):
        return value[0], value[1]
    return None


@dataclass
class ScreenState:
    classification: Classification
    text: str
    since: float  # monotonic time the classified state was first seen
    ansi: str | None = None
    # File hooks can fire behind a blocking dialog and never report its dismissal.
    dialog_authoritative: bool = False
    # Monotonic time the input box was first seen back at the bottom, in this run of screens showing it (None: it
    # does not show, or the runtime names none). Unset where the caller did not track it: `since`.
    box_since: float | None = None


@dataclass
class Effective:
    state: AgentState
    source: StateSource
    matched_rule: str | None
    pending: PendingAction | None


@dataclass
class LiveSession:
    hook: HookState | None = None
    screen: ScreenState | None = None
    last_message: str | None = None
    replied: tuple[str, float] | None = None  # that message and when its turn ended, set as one
    effective: Effective | None = None
    remote_id: str | None = None  # the same agent's Remote Control session (see claude_processes.py)
    transcript: str | None = None  # its Claude Code transcript file, when it has one
    event_offset: int = 0
    hook_transcript: str | None = None  # the transcript its hooks last named
    remembered_transcript: str | None = None  # last public transcript written to <id>.events (dedupes appends)
    works_in: str | None = None  # the folder its transcript's latest line was written in (`transcript_cwd.py`)
    title: str | None = None  # the name its Claude Code goes by, when it has one
    title_origin: AgentName | None = None  # where that name came from, and since when
    alt_screen: bool = False  # draws full screen: tmux keeps no scrollback for it
    attached: bool = False  # a terminal is attached to its tmux session
    linked: bool = False  # its link to the agent's own server is up: `hook` is what that server says
    linked_id: str | None = None  # the agent's own session its pane shows, as that server said (`remote_id`)
    # Held while `hook` is read, changed and saved (a hook's request, a link's thread): no update is lost.
    writing: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)
    in_background: bool = False  # its agent moved the conversation to a background process (Claude Code)
    suggestion: str | None = None  # the prompt its agent suggests in its empty input line (Claude Code)
    suggestion_seen: str | None = None  # the input line's text it was read from (read in colour once per text)
    queue: Queue = Queue.NONE  # whether a message waits in its queue, as its screen shows it (`queued.py`)
    trust_note: str | None = None  # why team trust left its trust dialog to the owner (`teamtrust/`)
    goal: str | None = None
    timer: str | None = None
    background_tasks: list[str] = field(default_factory=list)  # running tasks/timers/shells shown in terminal status
    # The model and the effort its screen last showed ("": none), each with when it last did (`tokens/in_use.py`).
    model_shown: tuple[str, datetime] | None = None
    effort_shown: tuple[str, datetime] | None = None
    model_logged: str | None = None  # the notice on screen of a change its log has too

    # Pending async follow-up questions read from the transcript while a collapsed prompt shows above the box.
    async_questions: TranscriptQuestionBatch | None = None
    # Id of an above-prompt async question batch the owner already answered or dismissed in muxtower.
    dismissed_async_question_id: str | None = None
    updated_at: datetime | None = None
    main_thread: str | None = None
    multiple_threads: bool = False
    adopted_guard: str | None = None  # checked against the current server, pane and pid before use
    pending_start: tuple[str, str] | None = None  # id and path awaiting a complete first record
    revision: int = 0  # changes of main, pending start or a SessionStart: a check made outside the lock names one
    evidence: int = 0  # a conflict set, seen again or resolved: a pane read names the one current before it
    conflict: str | None = None  # a novel verified root open beside the main: unknown until identity is verified
    attached_id: str | None = None  # pre-upgrade binding to discard on reconciliation

    @property
    def shared(self) -> bool:
        """The screen, its dialogs and the main's reports may belong to another thread: answer in Terminal."""
        return self.multiple_threads or self.conflict is not None

    def said(self, hook: HookState) -> None:
        """The latest reply, as `hook` has it, with when its turn ended."""
        self.last_message = hook.last_message
        both = hook.last_message is not None and hook.replied_at is not None
        self.replied = (hook.last_message, hook.replied_at) if both else None  # type: ignore[assignment]

    def advance(self, at: datetime) -> None:
        if self.updated_at is None or at > self.updated_at:
            self.updated_at = at


def active_async_question_id(screen: ScreenState | None, async_questions: TranscriptQuestionBatch | None) -> str | None:
    """Stable identifier for the currently visible above-prompt async question batch."""
    if screen is None or not screen.classification.above_prompt:
        return None
    if async_questions is not None:
        return async_questions.id
    return screen.classification.detail or screen.classification.rule


def _enrich_async_pending(
    c: Classification,
    options: list[Option],
    async_questions: TranscriptQuestionBatch | None,
) -> PendingAction:
    """Builds a PendingAction for a screen-matched attention rule, attaching any pending async questions
    read from the transcript (e.g. Codex's collapsed `Queued follow-up inputs / ? 1 question`)."""
    if c.above_prompt:
        if async_questions and async_questions.questions:
            questions = list(async_questions.questions)
            if all(q.options for q in questions):
                detail = questions[0].question if len(questions) == 1 else " · ".join(q.question for q in questions)
                return PendingAction(
                    state=c.state,
                    tool_name=ASYNC_TOOL_NAME,
                    detail=detail,
                    questions=questions,
                    kind=c.kind,
                    sender=c.sender,
                )
            detail = "\n\n".join(q.question for q in questions)
            return PendingAction(
                state=c.state,
                tool_name=ASYNC_TOOL_NAME,
                detail=detail,
                kind=c.kind,
                sender=c.sender,
                note="Type your answer in the message box and send.",
            )
        return PendingAction(
            state=c.state,
            tool_name=c.tool_name,
            detail=c.detail,
            options=options,
            kind=c.kind,
            sender=c.sender,
            note="Type your answer in the message box, or open the terminal to answer.",
        )
    shown_detail: str | None = c.detail
    shown_tool: str | None = c.tool_name
    if c.state == AgentState.NEEDS_ANSWER and async_questions and async_questions.questions and not shown_detail:
        questions = list(async_questions.questions)
        shown_detail = questions[0].question if len(questions) == 1 else " · ".join(q.question for q in questions)
        shown_tool = shown_tool or ASYNC_TOOL_NAME
    return PendingAction(
        state=c.state,
        tool_name=shown_tool,
        detail=shown_detail,
        options=options,
        kind=c.kind,
        sender=c.sender,
        resets_at=c.resets_at,
    )


def _hook_knows_better(hook: HookState | None, screen: ScreenState, now: float) -> bool:
    """A dialog, busy indicator, or error the screen rules see, when the agent's hooks say otherwise: words a
    dialog or status line uses, quoted on the screen (a reply, a diff), are no dialog or active turn. Hooks
    report the agent's own prompts (permission, question, plan), so an idle hook since that screen showed wins,
    and a busy hook wins briefly (redraw lag after approval) but yields once the dialog remains on screen past
    BUSY_DIALOG_GRACE_SECONDS (parallel tool calls, subagents, or runtimes without PermissionRequest); an idle
    (Stop) hook since a busy screen showed ends it (redraw lag or quoted busy text), while new work starting
    after that hook (`screen.since > hook.at`) still wins; trust dialogs show only at startup, before any hook,
    so once one came the screen's trust is not believed; and an error stands with the Stop that came with it,
    not against a hook well after it. A dialog the rules know only as one (`DIALOG`: a tip, /config, "Resume
    this conversation?") is no tool call: the agent shows it while idle, hooks never report it, and only a
    recent busy hook ends it."""
    if hook is None or hook.state in ATTENTION_STATES:
        return False
    state = screen.classification.state
    if screen.dialog_authoritative:
        # File hooks own ordinary turn state. Blocking dialogs are visible only on screen.
        return state in (AgentState.IDLE, AgentState.BUSY)
    if screen.classification.above_prompt and state in APPROVABLE_STATES:
        return hook.state != AgentState.BUSY and hook.at >= screen.since
    if screen.classification.kind == DIALOG:
        return hook.state == AgentState.BUSY and hook.at >= screen.since and now - hook.at < BUSY_DIALOG_GRACE_SECONDS
    if state == AgentState.BUSY:
        return hook.state == AgentState.IDLE and hook.at >= screen.since
    if state == AgentState.ERROR:  # an error the agent went on from: its Stop comes with it, a later hook after
        return hook.at - screen.since > ERROR_GRACE_SECONDS
    if state == AgentState.NEEDS_TRUST:
        return True
    if state in APPROVABLE_STATES and hook.at >= screen.since:
        return now - hook.at < BUSY_DIALOG_GRACE_SECONDS if hook.state == AgentState.BUSY else True
    return False


# A hook's "working" this fresh outlasts a screen still showing an earlier stopped turn (the redraw lags).
STOPPED_TURN_GRACE_SECONDS = 2.0
# How long a hook's prompt stands with neither the input box nor a known dialog on screen, for a runtime whose
# busy_stale_hidden is 0 ("always" for a hook's busy, never for a prompt).
HOOK_PROMPT_HIDDEN_SECONDS = 600.0


def _box_back_since(hook: HookState, screen: ScreenState, now: float) -> bool:
    """The hook's prompt is over by the screen: its input box back at the bottom (a runtime that names one) for
    STALE_HOOK_SECONDS, since the hook and since the screen last changed state."""
    shown = screen.classification.box_shown
    if shown is False:
        return False
    since = max(hook.at, screen.since)
    if shown:
        since = max(since, screen.box_since if screen.box_since is not None else screen.since)
    return now - since > STALE_HOOK_SECONDS


def _hidden_too_long(hook: HookState, screen: ScreenState, now: float, hidden: float) -> bool:
    """No input box (a runtime that names one) and no known dialog for the runtime's hidden wait since the hook:
    its `busy_stale_hidden`, or HOOK_PROMPT_HIDDEN_SECONDS where that is 0 or unset, so no prompt stands forever."""
    if screen.classification.box_shown is not False:
        return False
    return now - max(hook.at, screen.since) > (hidden or HOOK_PROMPT_HIDDEN_SECONDS)


def merge(
    hook: HookState | None,
    screen: ScreenState | None,
    now: float,
    busy_stale: float = 0.0,
    busy_stale_hidden: float = 0.0,
    linked: bool = False,
    has_background_tasks: bool = False,
    background_keeps_busy: bool = False,
    async_questions: TranscriptQuestionBatch | None = None,
    dismissed_async_id: str | None = None,
) -> Effective:
    if linked:
        return _linked(hook)
    if screen is not None and screen.classification.kind == PANEL:
        return _with_panel(
            hook, screen, now, busy_stale, busy_stale_hidden, has_background_tasks, background_keeps_busy
        )
    screen_state = screen.classification.state if screen else AgentState.UNKNOWN
    options: list[Option] = screen.classification.options if screen else []
    rule = screen.classification.rule if screen else None

    if screen is not None and (screen.classification.takes_text or screen.classification.login):
        c = screen.classification
        return Effective(
            screen_state,
            StateSource.SCREEN,
            rule,
            PendingAction(
                state=screen_state,
                kind=c.kind,
                options=options,
                takes_text=c.takes_text,
                login=c.login,
            ),
        )

    if hook is not None and hook.state in ATTENTION_STATES:
        no_dialog = screen is not None and screen_state not in APPROVABLE_STATES
        if no_dialog and screen is not None and _hidden_too_long(hook, screen, now, busy_stale_hidden):
            # No box for that long, and no dialog the rules know: the prompt is no longer believed. As a stale
            # "working": no finished turn (`turns.py`).
            return Effective(screen_state, StateSource.STALE_HOOK, None, None)
        cleared = screen is not None and (
            (screen_state == AgentState.BUSY and screen.since > hook.at)
            or (no_dialog and _box_back_since(hook, screen, now))
        )
        if not cleared:
            shown = screen if screen is not None and screen_state in APPROVABLE_STATES else None
            # The hook's own prompt, read by the generic dialog rules (AskUserQuestion): it is what the hook says.
            kind = shown.classification.kind if shown and shown.classification.kind != DIALOG else None
            pending = PendingAction(
                state=hook.state,
                tool_name=hook.tool_name,
                # A dialog of its own kind says more than the hook's notice ("A message … needs your approval").
                detail=(shown.classification.detail or hook.detail) if shown and kind else hook.detail,
                options=options if shown else [],
                questions=hook.questions,
                kind=kind,
                sender=shown.classification.sender if shown else None,
                resets_at=shown.classification.resets_at if shown else None,
            )
            return Effective(hook.state, StateSource.HOOK, rule, pending)

    overruled = screen is not None and _hook_knows_better(hook, screen, now)
    dismissed_async = (
        screen is not None
        and screen.classification.above_prompt
        and dismissed_async_id is not None
        and dismissed_async_id == active_async_question_id(screen, async_questions)
    )
    if screen is not None and screen_state in ATTENTION_STATES and not overruled and not dismissed_async:
        assert screen is not None
        pending = _enrich_async_pending(screen.classification, options, async_questions)
        return Effective(screen_state, StateSource.SCREEN, rule, pending)

    if (
        screen is not None
        and screen.classification.ends_turn
        and hook is not None
        and hook.state == AgentState.BUSY
        and now - hook.at > STOPPED_TURN_GRACE_SECONDS
        and not (has_background_tasks and (hook.background or background_keeps_busy))
    ):
        # The screen says the owner stopped the turn and no hook will. As a stale "working": no finished turn.
        return Effective(screen_state, StateSource.STALE_HOOK, rule, None)
    if (
        screen is not None
        and rule is not None
        and not overruled
        and not dismissed_async
        and not (screen_state == AgentState.IDLE and has_background_tasks and background_keeps_busy)
    ):
        return Effective(screen_state, StateSource.SCREEN, rule, None)
    if hook and screen and screen.dialog_authoritative and screen_state == hook.state:
        return Effective(hook.state, StateSource.HOOK, None, None)
    if (
        hook is not None
        and hook.state == AgentState.BUSY
        and busy_stale
        and screen is not None
        and not (has_background_tasks and (hook.background or background_keeps_busy))
    ):
        # Without the box the screen may hide work (a view of the agent's own): only a far longer wait ends it.
        # While an agent explicitly waits on background work (`hook.background`) or its runtime treats visible
        # background tasks as active work (`background_keeps_busy`), live tasks keep BUSY alive; once they clear
        # on an idle prompt box, expire on `busy_stale`.
        wait = busy_stale_hidden if screen.classification.box_missing else busy_stale
        if wait and now - max(hook.at, screen.since) > wait:
            # No Stop ever came (the turn failed or was interrupted), and the screen has long shown nothing at work.
            return Effective(screen_state, StateSource.STALE_HOOK, None, None)
    if has_background_tasks and background_keeps_busy:
        if hook is None or hook.state in (AgentState.IDLE, AgentState.BUSY, AgentState.UNKNOWN):
            return Effective(AgentState.BUSY, StateSource.SCREEN, "background-tasks", None)
    if hook is not None and hook.state not in ATTENTION_STATES:
        return Effective(hook.state, StateSource.HOOK, None, None)
    if dismissed_async:
        return Effective(AgentState.BUSY, StateSource.SCREEN, None, None)
    return Effective(screen_state, StateSource.DEFAULT, None, None)


def _linked(hook: HookState | None) -> Effective:
    """A live link's word: its state, its pending request; an idle the owner made by stopping a turn is said as
    `STALE_HOOK`, which no turn counts as finished (`turns.py`)."""
    if hook is None:
        return Effective(AgentState.UNKNOWN, StateSource.REMOTE, None, None)
    if hook.state in ATTENTION_STATES:
        pending = PendingAction(
            state=hook.state,
            tool_name=hook.tool_name,
            detail=hook.detail,
            questions=hook.questions,
            options=hook.options,
            request_id=hook.request_id,
        )
        return Effective(hook.state, StateSource.REMOTE, None, pending)
    source = StateSource.STALE_HOOK if hook.interrupted and hook.state == AgentState.IDLE else StateSource.REMOTE
    return Effective(hook.state, source, None, None)


def _with_panel(
    hook: HookState | None,
    screen: ScreenState,
    now: float,
    busy_stale: float,
    busy_stale_hidden: float,
    has_background_tasks: bool = False,
    background_keeps_busy: bool = False,
) -> Effective:
    """The agent's own panel the owner opened (`PANEL`: Claude Code's /config, /status…) asks nothing: the state
    is what it would be with no rule matching the screen (its hooks', else the screen's), and the panel is said
    as `pending.kind`, which no "needs you" counts. A prompt of the agent's that a hook still reports wins."""
    c = screen.classification
    plain = replace(screen, classification=replace(c, rule=None, kind=None, menu=None, detail=None))
    under = merge(
        hook,
        plain,
        now,
        busy_stale,
        busy_stale_hidden,
        has_background_tasks=has_background_tasks,
        background_keeps_busy=background_keeps_busy,
    )
    if under.state in ATTENTION_STATES:
        return under
    source = StateSource.SCREEN if under.source == StateSource.DEFAULT else under.source
    return Effective(under.state, source, c.rule, PendingAction(state=under.state, kind=PANEL, detail=c.detail))
