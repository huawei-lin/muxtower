"""What a screen says does not depend on how it is laid out (`runtimes/layout.py`): the rules that go by the last item
of the conversation, and the input box, over every width, height, draft and status bar."""

import pytest
from pydantic import ValidationError

from muxtower.runtimes.layout import Layout, LayoutConfig
from muxtower.runtimes.models import APPROVABLE_STATES
from muxtower.runtimes.models import AgentState as S
from muxtower.runtimes.spec import RuleConfig, Runtime, load_runtimes
from tests import screens
from tests.layouts import HEIGHTS, WIDTHS, cropped, drawn, reflowed, wrapped

RUNTIMES = load_runtimes(None)
SIGNED_OUT = "■ Your access token could not be refreshed. Please sign in again."
LIMITED = (
    "■ You’ve hit your usage limit. Visit https://example.com/usage to purchase more credits or try again at "
    "Dec 24th, 2026 3:07 PM."
)
WORKING = "• Working (1m 02s • esc to interrupt)"
QUEUED = "• Queued follow-up inputs\n  ↳ and then the docs\n    alt + ↑ edit last queued message"
WAITING = (
    "• Messages to be submitted after next tool call (press esc to interrupt and send immediately)\n  ↳ stop there"
)


@pytest.fixture
def codex() -> Runtime:
    return RUNTIMES["codex"]


def all_drawn(items: list[str], width: int, codex_wraps_at: str = "") -> list[tuple[str, str]]:
    above: list[str] = []
    says = 0  # where the item that says the state starts: before what waits to be sent
    for item in items:
        says = says if item in (QUEUED, WAITING) else len(above)
        above += [*wrapped(item, width, codex_wraps_at), ""]
    tail = len(above) - 1 - says
    return [(f"width={width} {how}", screen) for how, screen in drawn(above[:-1], "› ", "  ", tail)]


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize(
    ("items", "state"),
    [
        (["› say hi", SIGNED_OUT], S.ERROR),  # its wrapped lines start at column 0
        (["› say hi", LIMITED], S.ERROR),
        (["› say hi", LIMITED, QUEUED], S.ERROR),  # what waits to be sent is no later item
        (["› say hi", LIMITED, WAITING, QUEUED], S.ERROR),
        (["› say hi", WORKING], S.BUSY),
        (["› say hi", WORKING.replace("•", "◦", 1)], S.BUSY),
        (["› say hi", WORKING.removeprefix("• ")], S.BUSY),  # animations off
        (["› say hi", WORKING.replace("esc", "ctrl + g")], S.BUSY),  # another key
        (["› say hi", WORKING, QUEUED], S.BUSY),
        ([SIGNED_OUT, "› again", WORKING], S.BUSY),
        # Not now: said before, said of another, or no failure.
        ([SIGNED_OUT, "› again", "• Done."], S.IDLE),
        ([SIGNED_OUT, "› again"], S.IDLE),
        ([SIGNED_OUT, "› again", "• Done.", "─ Worked for 5s • 5:21 PM ─"], S.IDLE),
        (["› why?", "• It printed:\n  " + SIGNED_OUT + "\n  and stopped."], S.IDLE),
        (["› what is this\n  " + SIGNED_OUT], S.IDLE),
        (["• It shows (12s • esc to interrupt) while it works.", "› thanks"], S.IDLE),
        (["› stop", "■ Conversation interrupted - use /feedback if something went wrong"], S.IDLE),
    ],
)
def test_codex_s_last_item_says_its_state_however_it_is_laid_out(
    codex: Runtime, items: list[str], state: S, width: int
) -> None:
    quoting = any("\n  ■" in item for item in items)  # its own lines, indented as it draws them
    found = all_drawn(items, width, "  " if quoting else "")
    wrong = [(how, c.state.value) for how, screen in found if (c := codex.classify(screen)).state != state]
    assert len(found) > 60 and wrong == []
    if state == S.ERROR:  # its words, whole, however they wrap (a word longer than the pane is cut in two)
        said = "".join(next(i for i in items if i.startswith("■")).removeprefix("■").split())
        assert {"".join((codex.classify(screen).detail or "").split()) for _, screen in found} == {said}
    assert [how for how, screen in found if not codex.classify(screen).box_shown] == []


def test_an_error_quoted_in_the_draft_is_none(codex: Runtime) -> None:
    for width in WIDTHS:
        screen = "• ok\n\n" + "\n".join(wrapped("› why\n  " + SIGNED_OUT, width, "  ")) + "\n\n  status"
        assert codex.classify(screen).state == S.IDLE and codex.classify(screen).box_shown


@pytest.mark.parametrize("runtime", [n for n, r in RUNTIMES.items() if r.layout])
@pytest.mark.parametrize("width", WIDTHS)
def test_no_dialog_is_read_as_an_input_box(runtime: str, width: int) -> None:
    """Every dialog the tests know of a runtime with a layout, also right under a message of the owner's."""
    rt = RUNTIMES[runtime]
    assert rt.layout is not None
    dialogs = {
        name: text
        for name, text in vars(screens).items()
        if name.startswith(runtime.upper().replace("-", "_") + "_")
        and name != "CODEX_QUOTED_CHOICES"  # a draft that quotes one
        and rt.classify(text).state in APPROVABLE_STATES
    }
    assert len(dialogs) >= 8
    for name, text in dialogs.items():
        for echoed in ("", "› Plan the launch\n", "› Plan the launch\n\n", "› Plan the launch\n  and more\n\n"):
            screen = reflowed((echoed + text).rstrip(), width)
            for height in (6, *HEIGHTS):
                shown = cropped(screen, height)
                assert rt.layout.read(shown.splitlines()).composer is None, (name, echoed, width, height)
                assert not rt.composer_empty(shown), (name, echoed, width, height)


def test_what_cannot_be_told_from_a_menu_or_would_run_as_a_command_is_no_known_input_box(codex: Runtime) -> None:
    for draft in ("› 1. fix the login", "› 1. fix the login\n  2. ship it", "! ls"):
        shown = codex.classify(f"› say hi\n\n{SIGNED_OUT}\n\n{draft}\n\n  status")
        assert shown.box_shown is False and shown.state == S.ERROR
        assert codex.classify(f"› say hi\n\n{WORKING}\n\n{draft}\n\n  status").state == S.BUSY
    assert codex.classify("• Done.\n\n» draft\n\n  status").box_shown
    assert codex.classify("• Done.\n\n› draft\n\nnot indented").box_shown is False


def test_an_error_off_the_screen_is_not_guessed(codex: Runtime) -> None:
    """The rollout says it then (`agents/codex/rollout.py`)."""
    screen = f"› say hi\n\n{SIGNED_OUT}\n\n› draft" + "\n  more" * 60 + "\n\n  status"
    assert codex.classify(screen).state == S.ERROR
    assert codex.classify(cropped(screen, 24)).state == S.IDLE


def test_a_layout_is_checked_as_it_loads() -> None:
    fits = {"bottom": ">", "under": " |$", "composer": ">", "item": "[*]"}
    with pytest.raises(ValidationError):
        LayoutConfig(**{**fits, "under": ""})
    with pytest.raises(ValueError, match="layout.item"):
        Layout("mine", LayoutConfig(**{**fits, "item": "("}))
    for extra in ({"above_prompt": True}, {"state": "needs_answer"}):
        with pytest.raises(ValidationError, match="last_item"):
            RuleConfig(**{"name": "x", "state": "error", "pattern": "x", "last_item": True, **extra})  # type: ignore[arg-type]


HINT = "\x1b[2mAsk Codex to do anything\x1b[22m"


@pytest.mark.parametrize("width", WIDTHS)
def test_what_is_typed_is_read_however_it_is_laid_out(codex: Runtime, width: int) -> None:
    for how, screen in all_drawn(["› say hi", LIMITED], width):
        lines = int(how.split("draft=")[1].split()[0])
        assert codex.typed_in(screen) == "\n  ".join(f"draft {n}" for n in range(lines)), how
        assert codex.typed_text(screen) and not codex.composer_empty(screen), how
        if lines == 1:
            empty = screen.replace("› draft 0", f"› {HINT}")
            assert codex.typed_text(empty) == "" and codex.composer_empty(empty), how


def test_a_draft_that_reads_like_a_dialog_is_still_a_draft(codex: Runtime) -> None:
    """Never taken for an empty box, which a message would be typed into; whether it is a dialog is not known."""
    screen = "• Done.\n\n› say: press enter to confirm\n\n  status"
    assert codex.typed_text(screen) == "say: press enter to confirm"
    assert not codex.composer_empty(screen)


@pytest.mark.parametrize("screen", ["", "• Done.", "! \n\n  status", "• Done.\n\n› \n\nout of place"])
def test_an_input_box_not_seen_for_certain_is_not_empty(codex: Runtime, screen: str) -> None:
    assert not codex.composer_empty(screen)
