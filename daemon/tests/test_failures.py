"""A turn that failed is the session's state until a later turn, whoever said so and whatever the screen shows since."""

import pytest

from muxtower.hooks.events import HookEvent, apply_event
from muxtower.hooks.linked import LinkedEvent, apply_linked
from muxtower.hooks.linked import LinkedKind as K
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import APPROVABLE_STATES
from muxtower.runtimes.models import AgentState as S
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.failures import after_event, after_linked, after_screen
from muxtower.sessions.live import LiveSession, ScreenState, merge
from tests import screens

RUNTIMES = load_runtimes(None)
CODEX_ERROR = "› say hi\n\n■ Your access token could not be refreshed. Please sign in again.\n\n"
CODEX_BOX = "› draft\n\n  status"
CLAUDE_BOX = "─" * 40 + "\n❯ \n" + "─" * 40 + "\n  ? for shortcuts"


class Pane:
    """One session as the daemon keeps it: hooks, screens and the clock, in the order they come."""

    def __init__(self, runtime: str, monkeypatch: pytest.MonkeyPatch) -> None:
        self.runtime, self.live, self.now, self.linked = RUNTIMES[runtime], LiveSession(), 1000.0, False
        monkeypatch.setattr("time.monotonic", lambda: self.now)

    def hook(self, name: str, **fields: object) -> S:
        event = HookEvent(hook_event_name=name, **fields)  # type: ignore[arg-type]
        self.live.hook = apply_event(self.live.hook, event)
        self.live.failure = after_event(self.live.failure, event, self.runtime.errors, self.now)
        return self.state()

    def link(self, event: LinkedEvent) -> S:
        self.linked = True
        self.live.hook = apply_linked(self.live.hook, event)
        self.live.failure = after_linked(self.live.failure, event, self.runtime.errors, self.now)
        return self.state()

    def screen(self, text: str, later: float = 1.0) -> S:
        self.now += later
        found, before = self.runtime.classify(text), self.live.screen
        same = before is not None and before.classification.state == found.state
        self.live.screen = ScreenState(found, text, before.since if same and before else self.now)
        return self.state()

    def state(self) -> S:
        live, c = self.live, self.runtime.config
        if not self.linked:
            live.failure = after_screen(live.failure, live.hook, live.screen, self.runtime.errors, self.now)
        stale = c.busy_stale_seconds, c.busy_stale_hidden
        self.effective = merge(live.hook, live.screen, self.now, *stale, self.linked, live.failure)
        return self.effective.state


def test_an_error_on_the_screen_ends_a_stale_busy_and_outlasts_the_screen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pane = Pane("codex", monkeypatch)
    pane.hook("UserPromptSubmit")
    assert pane.screen("› say hi\n\n• Working (1s • esc to interrupt)\n\n" + CODEX_BOX) == S.BUSY
    assert pane.screen(CODEX_ERROR + CODEX_BOX, later=3) == S.ERROR
    assert pane.live.failure and pane.live.failure.kind == ErrorKind.LOGIN_REQUIRED
    assert pane.effective.pending and "sign in again" in (pane.effective.pending.detail or "")
    # A draft so tall that nothing of it is left on the screen, for an hour.
    for _ in range(3):
        assert pane.screen("  more\n" * 40 + "\n  status", later=1200) == S.ERROR
    assert pane.hook("UserPromptSubmit") == S.BUSY


def test_the_same_error_twice_in_a_row_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    pane = Pane("codex", monkeypatch)
    pane.hook("UserPromptSubmit")
    assert pane.screen(CODEX_ERROR + CODEX_BOX, later=3) == S.ERROR
    assert pane.hook("UserPromptSubmit") == S.BUSY
    assert pane.screen(CODEX_ERROR + CODEX_BOX, later=0.5) == S.BUSY  # maybe drawn before that prompt
    assert pane.screen(CODEX_ERROR + CODEX_ERROR + CODEX_BOX, later=2) == S.ERROR


def test_an_error_before_the_prompt_that_runs_now_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    pane = Pane("codex", monkeypatch)
    pane.hook("UserPromptSubmit")
    for later in (1, 5, 60):
        assert (
            pane.screen(CODEX_ERROR + "› again\n\n• Working (3s • esc to interrupt)\n\n" + CODEX_BOX, later) == S.BUSY
        )


@pytest.mark.parametrize(
    ("text", "code", "kind"),
    [
        ("You've hit your limit · resets 3pm", "rate_limit", ErrorKind.USAGE_LIMIT),
        ("API Error: Rate limit reached", "rate_limit", ErrorKind.RATE_LIMITED),
        ("Not logged in", "authentication_failed", ErrorKind.LOGIN_REQUIRED),
    ],
)
def test_a_failure_its_hook_told_of_stands_with_the_box_back_and_while_it_waits(
    monkeypatch: pytest.MonkeyPatch, text: str, code: str, kind: ErrorKind
) -> None:
    pane = Pane("claude-code", monkeypatch)
    pane.hook("UserPromptSubmit")
    assert pane.hook("StopFailure", error=code, last_assistant_message=text) == S.ERROR
    for _ in range(3):
        assert pane.screen(f"❯ hi\n\n● {text}\n\n{CLAUDE_BOX}", later=30) == S.ERROR
    assert pane.hook("Notification", notification_type="idle_prompt") == S.ERROR
    assert pane.hook("PostToolUse", tool_name="Read", agent_id="a1") == S.ERROR  # a subagent's
    assert pane.live.failure and pane.live.failure.kind == kind
    assert pane.effective.pending and pane.effective.pending.detail == text
    assert (pane.effective.pending.resets_at is not None) == ("resets" in text)


@pytest.mark.parametrize("ends", ["UserPromptSubmit", "PreToolUse", "Stop", "SessionStart", "Interrupt"])
def test_a_later_turn_or_conversation_ends_it(monkeypatch: pytest.MonkeyPatch, ends: str) -> None:
    pane = Pane("claude-code", monkeypatch)
    pane.hook("StopFailure", error="server_error")
    assert pane.hook(ends) != S.ERROR and pane.live.failure is None


def test_work_the_screen_shows_since_ends_it(monkeypatch: pytest.MonkeyPatch) -> None:
    pane = Pane("claude-code", monkeypatch)
    pane.hook("StopFailure", error="server_error")
    assert pane.screen(f"❯ hi\n\n✢ Misting… (2s · ↓ 1 tokens)\n\n{CLAUDE_BOX}") == S.BUSY
    assert pane.live.failure is None


def test_a_dialog_wins_over_it_and_it_is_back_once_the_dialog_is_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    pane = Pane("claude-code", monkeypatch)
    pane.hook("StopFailure", error="authentication_failed", last_assistant_message="Not logged in")
    assert pane.screen(screens.PERMISSION, later=5) == S.NEEDS_PERMISSION
    assert pane.screen(f"❯ hi\n\n{CLAUDE_BOX}", later=60) == S.ERROR


def test_a_linked_servers_idle_after_its_error_is_that_turns_end(monkeypatch: pytest.MonkeyPatch) -> None:
    pane = Pane("opencode", monkeypatch)
    pane.link(LinkedEvent(K.TURN_STARTED))
    assert pane.link(LinkedEvent(K.ERROR, error="APIError: it broke")) == S.ERROR
    assert pane.link(LinkedEvent(K.TURN_ENDED)) == S.ERROR
    assert pane.effective.pending and pane.effective.pending.detail == "APIError: it broke"
    assert pane.link(LinkedEvent(K.TURN_STARTED)) == S.BUSY
    assert pane.link(LinkedEvent(K.TURN_ENDED, last_message="Done.")) == S.IDLE


@pytest.mark.parametrize("runtime", list(RUNTIMES))
@pytest.mark.parametrize("asked", ["permission", "question", "plan"])
def test_a_hooks_prompt_stands_over_every_dialog_the_tests_know(
    monkeypatch: pytest.MonkeyPatch, runtime: str, asked: str
) -> None:
    """Whether the box shows comes from the layout now: it must not end a prompt that still waits."""
    prefix = {"claude-code": "", "antigravity": "AGY_"}.get(runtime, runtime.upper() + "_")
    others = ("CODEX_", "AGY_", "OPENCODE_")
    dialogs = {
        name: text
        for name, text in vars(screens).items()
        if isinstance(text, str)
        and name.isupper()
        and (name.startswith(prefix) if prefix else not name.startswith(others))
        and RUNTIMES[runtime].classify(text).state in APPROVABLE_STATES
    }
    assert dialogs
    state = {"permission": S.NEEDS_PERMISSION, "question": S.NEEDS_ANSWER, "plan": S.PLAN_REVIEW}[asked]
    for name, text in dialogs.items():
        pane = Pane(runtime, monkeypatch)
        pane.hook("Notification", notification_type="permission_prompt")
        assert pane.live.hook
        pane.live.hook.state = state
        for later in (1, 9, 30, 300):
            assert pane.screen(text, later) in APPROVABLE_STATES, (name, later)
