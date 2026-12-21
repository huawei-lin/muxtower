"""Approve/deny. Keys are sent only after re-reading the live screen, never on cached state alone."""

import logging
import os
import time
from collections.abc import Callable

from muxtower.approval.answers import TerminalAnswers, check_answers, find
from muxtower.approval.models import ApprovalResult
from muxtower.errors import Conflict, Invalid, Unavailable
from muxtower.runtimes.models import APPROVABLE_STATES, PANEL, AgentState, PendingQuestion
from muxtower.runtimes.spec import INTERACTION_RULE, Classification, Runtime, Step
from muxtower.sessions.live import ScreenState, active_async_question_id, merge
from muxtower.sessions.models import StateSource
from muxtower.sessions.pane_threads import note_of
from muxtower.sessions.ports import SessionRecord
from muxtower.sessions.service import SessionService
from muxtower.terminal.ports import PaneRef, TmuxPort

logger = logging.getLogger("muxtower.approval")

# Hooks fire before the dialog is drawn. When no screen rule recognises the dialog (custom theme, new
# agent version), a hook-reported dialog is trusted only after it has had time to render.
HOOK_ONLY_SETTLE_SECONDS = 1.0
OPEN_WAIT_SECONDS = 0.8
OPEN_POLL_SECONDS = 0.1
PASTE_ENTER_SECONDS = 0.3


def send_steps(tmux: TmuxPort, pane: PaneRef, steps: list[Step]) -> None:
    """A runtime's steps typed into a pane, in order: text as typed, a key by its tmux name (deny, interrupt)."""
    for step in steps:
        if step.text is not None:
            tmux.send_text(pane, step.text)
        elif step.key is not None:
            tmux.send_key(pane, step.key)


def _format_answers(questions: list[PendingQuestion], picked: list[list[str]]) -> str:
    if len(questions) == 1:
        return ", ".join(picked[0])
    return "\n".join(f"{q.question}: {', '.join(ans)}" for q, ans in zip(questions, picked, strict=True))


class ApprovalService:
    def __init__(self, sessions: SessionService, guarded: Callable[[SessionRecord], bool]) -> None:
        self.guarded = guarded
        self.sessions = sessions

    def _fresh(self, record: SessionRecord, runtime: Runtime) -> tuple[AgentState, ScreenState, StateSource]:
        if (live := self.sessions.live_of(record.id)).shared:
            raise Conflict(note_of(live))
        text = self.sessions.tmux.capture(record.pane)
        if text is None:
            raise Conflict("pane is gone")
        now = time.monotonic()
        screen = ScreenState(runtime.classify(text), text, since=now)
        live = self.sessions.live_of(record.id)
        c = runtime.config
        effective = merge(
            live.hook,
            screen,
            now,
            c.busy_stale_seconds,
            c.busy_stale_hidden,
            async_questions=live.async_questions,
            dismissed_async_id=live.dismissed_async_question_id,
        )
        return effective.state, screen, effective.source

    def _runtime(self, record: SessionRecord) -> Runtime:
        runtime = self.sessions.runtime_of(record)
        if runtime is None:
            raise Invalid(f"no runtime definition for {record.runtime!r}")
        return runtime

    def _check(self, record: SessionRecord, strict: bool) -> tuple[Runtime, AgentState, ScreenState]:
        runtime = self._runtime(record)
        return runtime, *self._checked(record, runtime, self._fresh(record, runtime), strict)

    def _checked(
        self, record: SessionRecord, runtime: Runtime, fresh: tuple[AgentState, ScreenState, StateSource], strict: bool
    ) -> tuple[AgentState, ScreenState]:
        """A prompt to answer is on the screen just read (`fresh`), or a hook's has had time to show; else 409."""
        state, screen, source = fresh
        on_screen = screen.classification.state in APPROVABLE_STATES
        if state not in APPROVABLE_STATES:
            raise Conflict(f"nothing to approve (state={state})")
        if not on_screen:
            hook = self.sessions.live[record.id].hook
            settled = hook is not None and time.monotonic() - hook.at >= HOOK_ONLY_SETTLE_SECONDS
            unrecognised = screen.classification.rule is None
            readable = runtime.parse_menu(screen.text) is not None
            if strict or source != StateSource.HOOK or not (settled and unrecognised and readable):
                raise Conflict("the dialog is not on screen yet")
        return state, screen

    def _send(self, record: SessionRecord, steps: list[Step]) -> None:
        if self.guarded(record):
            raise Conflict(note_of(self.sessions.live_of(record.id)))
        send_steps(self.sessions.tmux, record.pane, steps)

    def pane_folder(self, record: SessionRecord) -> str | None:
        """Where tmux says the session's pane is now (its process's folder), or None."""
        for pane in self.sessions.tmux.list_panes(record.pane.socket):
            if pane.pane_id == record.pane.pane_id:
                return pane.cwd or None
        return None

    def _team_folder(
        self, record: SessionRecord, runtime: Runtime, screen: ScreenState, folder: str, wide: bool
    ) -> str:
        """Team trust answers only the workspace dialog naming exactly `folder` (a real path), on this capture, with
        the pane in it, trusting no more than was compared (`wide`: the whole repository): the key of its rule's
        `trust_option` there, picked explicitly (nothing recommends trusting). Unavailable otherwise: nothing is
        typed, and the owner answers."""
        rule = next((r for r in runtime.config.rules if r.name == screen.classification.rule), None)
        if rule is None or not rule.team_trust:
            raise Unavailable("the dialog on screen is not the workspace trust dialog")
        detail = (screen.classification.detail or "").strip()
        if not detail or "…" in detail or "\n" in detail or not detail.startswith(("/", "~")):
            raise Unavailable("the dialog does not name the whole folder")
        if os.path.realpath(os.path.expanduser(detail)) != folder:
            raise Unavailable("the dialog names another folder")
        pane = self.pane_folder(record)
        if pane is None or os.path.realpath(pane) != folder:
            raise Unavailable("the pane is in another folder")
        if not wide and runtime.trusts_repository(rule.name, screen.text):
            raise Unavailable("the dialog trusts the whole repository, and only the folder's worktree was compared")
        menu = screen.classification.menu or runtime.parse_menu(screen.text)
        trusting = runtime.trust_options.get(rule.name)
        options = menu.options if menu is not None and trusting is not None else []
        found = [o.key for o in options if trusting is not None and trusting.search(o.label)]  # a timeout is no match
        if len(found) != 1:
            raise Unavailable("the dialog shows no one choice that trusts the folder")
        return found[0]

    def _wait_opened(
        self, record: SessionRecord, runtime: Runtime, *, first_label: str | None = None
    ) -> tuple[bool, Classification]:
        """Waits briefly after sending `open` keys for a collapsed above-prompt banner to open its TUI pane."""
        deadline = time.monotonic() + OPEN_WAIT_SECONDS
        last = Classification(AgentState.UNKNOWN, None)
        while True:
            text = self.sessions.tmux.capture(record.pane) or ""
            last = runtime.classify(text)
            if first_label is not None:
                menu = last.menu or runtime.parse_menu(text)
                if menu is not None and find(menu, first_label) is not None:
                    return True, last
            elif not last.above_prompt:
                return True, last
            if time.monotonic() >= deadline:
                return False, last
            time.sleep(OPEN_POLL_SECONDS)

    def _paste_answer(self, record: SessionRecord, runtime: Runtime, text: str) -> None:
        self.sessions.tmux.paste(record.pane, text)
        time.sleep(max(runtime.config.enter_delay, PASTE_ENTER_SECONDS))
        self.sessions.tmux.send_key(record.pane, "Enter")

    def approve(
        self,
        session_id: str,
        option: str | None,
        strict: bool = False,
        answers: list[list[str]] | None = None,
        team_folder: str | None = None,
        team_wide: bool = True,
    ) -> ApprovalResult:
        """`team_folder`: team trust answers (`teamtrust/`), only the workspace dialog naming that folder;
        `team_wide`: what it compared covers the whole repository (else only a dialog about the folder alone)."""
        record = self.sessions.record(session_id)
        runtime, state, screen = self._check(record, strict)
        if team_folder is not None:
            option = self._team_folder(record, runtime, screen, team_folder, team_wide)
        if screen.classification.takes_text:
            raise Conflict("the dialog takes a typed answer")
        if answers is not None:
            live = self.sessions.live_of(record.id)
            questions = (
                list(live.hook.questions)
                if live.hook and live.hook.questions
                else list(live.async_questions.questions)
                if live.async_questions
                else []
            )
            picked = check_answers(questions, answers)

            def read() -> str:
                return self.sessions.tmux.capture(record.pane) or ""

            if screen.classification.above_prompt:
                opened = False
                if open_steps := runtime.open_keys(screen.classification.rule):
                    self._send(record, open_steps)
                    opened, _ = self._wait_opened(record, runtime, first_label=picked[0][0])
                if opened:
                    TerminalAnswers(runtime, read, lambda steps: self._send(record, steps)).run(questions, picked)
                else:
                    self._paste_answer(record, runtime, _format_answers(questions, picked))
                live.dismissed_async_question_id = active_async_question_id(screen, live.async_questions)
                live.effective = None
                return ApprovalResult(session_id=session_id, state=state, option="answers")

            TerminalAnswers(runtime, read, lambda steps: self._send(record, steps)).run(questions, picked)
            return ApprovalResult(session_id=session_id, state=state, option="answers")
        menu = screen.classification.menu
        if menu is None and screen.classification.rule != INTERACTION_RULE:
            # A dialog told by its interaction area has only its live block's choices: any other list on screen
            # may be an older one, and keys picked from it would answer the dialog wrongly.
            menu = runtime.parse_menu(screen.text)
        if menu is None or not menu.options:
            raise Conflict("cannot read the choices on screen; answer from the terminal view")
        if option is not None and option not in {o.key for o in menu.options}:
            raise Invalid(f"no option {option!r} on screen")
        chosen = option or runtime.choose_option(state, menu.options)
        if chosen is None:
            raise Conflict("no approving choice on screen; pick an option")
        self._send(record, runtime.select_steps(menu, chosen))
        return ApprovalResult(session_id=session_id, state=state, option=chosen)

    def deny(self, session_id: str) -> ApprovalResult:
        """Deny the prompt on screen; or close the agent's own panel the owner opened (`PANEL`), read live too."""
        record = self.sessions.record(session_id)
        runtime = self._runtime(record)
        fresh = self._fresh(record, runtime)  # one capture, for both
        if fresh[1].classification.kind == PANEL:
            self._send(record, runtime.panel_close)
            return ApprovalResult(session_id=session_id, state=fresh[0], option=None)
        state, screen = self._checked(record, runtime, fresh, strict=False)
        if screen.classification.above_prompt:
            live = self.sessions.live_of(record.id)
            if open_steps := runtime.open_keys(screen.classification.rule):
                self._send(record, open_steps)
                opened, after = self._wait_opened(record, runtime)
                if opened:
                    self._send(record, runtime.deny_keys(after.rule))
            live.dismissed_async_question_id = active_async_question_id(screen, live.async_questions)
            live.effective = None
            return ApprovalResult(session_id=session_id, state=state, option=None)
        self._send(record, runtime.deny_keys(screen.classification.rule))
        return ApprovalResult(session_id=session_id, state=state, option=None)
