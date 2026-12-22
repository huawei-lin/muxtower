"""A past prompt echoed above the input box ("❯ " and its wrapped lines, indented) lines up like a list of
choices under a cursor. It is never one: an error (or any state that asks nothing) carries no options, and a
menu is read only where a dialog can be, never from the conversation above the box. Tapping such an "option"
would type the prompt's text back into the agent."""

from muxtower.hooks.events import HookEvent, apply_event
from muxtower.notify.text import attention_text
from muxtower.runtimes.models import AgentState, Option
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.live import ScreenState, merge
from muxtower.sessions.models import PendingAction
from tests import screens
from tests.screens import RULE
from tests.test_notify_text import session as notify_session


def claude():  # type: ignore[no-untyped-def]
    return load_runtimes(None)["claude-code"]


ECHO = """\
❯ [muxtower task from Planner (lead for the
  launch plan) · build-box~a1b2c3] From the
  owner: passing on an update about the
  launch checklist for acme/web, see the
  notes in docs/launch.md"""

# The turn failed at once: the error under the prompt, Claude Code's offer to resend in the input box.
ERROR_RESEND_IN_BOX = f"""\
● Done with the earlier step.

{ECHO}

● API Error: Connection refused (ECONNREFUSED)

{RULE}
❯ Resend your message to try again
{RULE}
  ⏵⏵ auto mode on (shift+tab to cycle)
"""

# The same, with the resend line above an empty input box.
ERROR_RESEND_ABOVE_BOX = f"""\
{ECHO}
  ⎿  API Error: Connection refused (ECONNREFUSED)
❯ Resend your message to try again

{RULE}
❯ 
{RULE}
  ⏵⏵ auto mode on (shift+tab to cycle)
"""

# No input box at the bottom (a layout the box's pattern misses): the whole screen is where a dialog could be.
ERROR_RESEND_NO_BOX = f"""\
{ECHO}
  ⎿  API Error: Connection refused (ECONNREFUSED)
❯ Resend your message to try again
"""


def test_an_error_after_an_echoed_prompt_has_no_options() -> None:
    found = claude().classify(ERROR_RESEND_IN_BOX)
    assert (found.state, found.rule) == (AgentState.ERROR, "api-error")
    assert found.menu is None and found.options == []
    effective = merge(None, ScreenState(found, ERROR_RESEND_IN_BOX, since=0.0), now=1.0)
    assert effective.state == AgentState.ERROR
    assert effective.pending is not None and effective.pending.options == []


def test_an_echoed_prompt_is_never_a_menu() -> None:
    for screen in (ERROR_RESEND_IN_BOX, ERROR_RESEND_ABOVE_BOX):
        assert claude().parse_menu(screen) is None, screen
        assert claude().classify(screen).options == []
    # Without a box the echo could still line up under a cursor; it asks nothing, so no rule reads it.
    found = claude().classify(ERROR_RESEND_NO_BOX)
    assert found.state not in (AgentState.NEEDS_ANSWER, AgentState.NEEDS_PERMISSION) and found.options == []


def test_a_failed_turn_the_hook_reports_has_no_options_and_is_no_question() -> None:
    hook = apply_event(None, HookEvent(hook_event_name="StopFailure", message="API Error: Connection refused"))
    assert hook is not None and hook.state == AgentState.ERROR
    for screen in (ERROR_RESEND_IN_BOX, ERROR_RESEND_ABOVE_BOX, ERROR_RESEND_NO_BOX):
        shown = ScreenState(claude().classify(screen), screen, since=0.0)
        effective = merge(hook, shown, now=hook.at + 1)
        assert effective.state == AgentState.ERROR
        assert effective.pending is not None and effective.pending.options == []


def test_no_pending_that_asks_nothing_keeps_options() -> None:
    stray = [Option(key="1", label="[muxtower task from Planner"), Option(key="2", label="launch plan)")]
    for state in (AgentState.ERROR, AgentState.IDLE, AgentState.BUSY):
        pending = PendingAction(state=state, options=stray, recommended="1")
        assert (pending.options, pending.recommended) == ([], None)
    assert PendingAction(state=AgentState.NEEDS_ANSWER, options=stray).options == stray


def test_a_real_dialog_under_an_echoed_prompt_keeps_its_own_choices() -> None:
    screen = f"{ECHO}\n\n{screens.DIALOG_RESUME}"
    mine = claude().classify(screens.DIALOG_RESUME)
    found = claude().classify(screen)
    assert found.state == AgentState.NEEDS_ANSWER
    assert [o.label for o in found.options] == [o.label for o in mine.options]


def test_an_error_notification_says_error_not_question() -> None:
    session = notify_session(state=AgentState.ERROR, pending=PendingAction(state=AgentState.ERROR, detail="API Error"))
    assert attention_text(session)[1].startswith("Its turn failed: an error. API Error")


def test_codex_an_error_after_a_wrapped_prompt_has_no_options() -> None:
    codex = load_runtimes(None)["codex"]
    screen = (
        "› [muxtower task from Planner (lead for the\n"
        "  launch plan) · build-box~a1b2c3] From the\n"
        "  owner: passing on an update about the\n"
        "  launch checklist for acme/web\n\n"
        "■ stream disconnected before completion: Connection refused\n\n"
        "› Ask Codex to do anything\n\n"
        "  gpt-5.5 default · ~/projects/web\n"
    )
    found = codex.classify(screen)
    assert found.state == AgentState.ERROR and found.options == []
    assert codex.parse_menu(screen) is None
