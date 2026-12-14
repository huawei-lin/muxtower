"""Approve/deny. Keys are sent only after re-reading the live screen, never on cached state alone."""

import logging
import time

from muxtower.approval.answers import TerminalAnswers, check_answers
from muxtower.approval.models import ApprovalResult
from muxtower.errors import Conflict, Invalid
from muxtower.runtimes.models import APPROVABLE_STATES, PANEL, AgentState
from muxtower.runtimes.spec import Runtime, Step
from muxtower.sessions.live import ScreenState, merge
from muxtower.sessions.models import StateSource
from muxtower.sessions.ports import SessionRecord
from muxtower.sessions.service import SessionService
from muxtower.terminal.ports import PaneRef, TmuxPort

logger = logging.getLogger("muxtower.approval")

# Hooks fire before the dialog is drawn. When no screen rule recognises the dialog (custom theme, new
# agent version), a hook-reported dialog is trusted only after it has had time to render.
HOOK_ONLY_SETTLE_SECONDS = 1.0


def send_steps(tmux: TmuxPort, pane: PaneRef, steps: list[Step]) -> None:
    """A runtime's steps typed into a pane, in order: text as typed, a key by its tmux name (deny, interrupt)."""
    for step in steps:
        if step.text is not None:
            tmux.send_text(pane, step.text)
        elif step.key is not None:
            tmux.send_key(pane, step.key)


class ApprovalService:
    def __init__(self, sessions: SessionService) -> None:
        self.sessions = sessions

    def _fresh(self, record: SessionRecord, runtime: Runtime) -> tuple[AgentState, ScreenState, StateSource]:
        text = self.sessions.tmux.capture(record.pane)
        if text is None:
            raise Conflict("pane is gone")
        now = time.monotonic()
        screen = ScreenState(runtime.classify(text), text, since=now)
        live = self.sessions.live_of(record.id)
        effective = merge(live.hook, screen, now)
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
        send_steps(self.sessions.tmux, record.pane, steps)

    def approve(
        self, session_id: str, option: str | None, strict: bool = False, answers: list[list[str]] | None = None
    ) -> ApprovalResult:
        record = self.sessions.record(session_id)
        runtime, state, screen = self._check(record, strict)
        if screen.classification.takes_text:
            raise Conflict("the dialog takes a typed answer")
        if answers is not None:
            hook = self.sessions.live_of(record.id).hook
            questions = hook.questions if hook else []
            picked = check_answers(questions, answers)

            def read() -> str:
                return self.sessions.tmux.capture(record.pane) or ""

            TerminalAnswers(runtime, read, lambda steps: self._send(record, steps)).run(questions, picked)
            return ApprovalResult(session_id=session_id, state=state, option="answers")
        menu = screen.classification.menu or runtime.parse_menu(screen.text)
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
        state, _ = self._checked(record, runtime, fresh, strict=False)
        self._send(record, runtime.deny_keys(fresh[1].classification.rule))
        return ApprovalResult(session_id=session_id, state=state, option=None)
