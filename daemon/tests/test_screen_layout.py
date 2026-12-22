"""What a screen says does not depend on how it is laid out (`runtimes/layout.py`): the rules that go by the last item
of the conversation, and the input box, over every width, height, draft and status bar."""

import pytest
from pydantic import ValidationError

from muxtower.hooks.events import HookEvent, apply_event
from muxtower.runtimes.layout import Layout, LayoutConfig
from muxtower.runtimes.models import APPROVABLE_STATES
from muxtower.runtimes.models import AgentState as S
from muxtower.runtimes.spec import RuleConfig, Runtime, SubmitConfig, load_runtimes
from muxtower.sessions.live import HookState, ScreenState, merge
from tests import screens
from tests.layouts import HEIGHTS, WIDTHS, boxed, cropped, cut, drawn, reflowed, wrapped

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


CUT_REPLIES = [
    "Renamed the helpers (a few more…",
    "Done (3…",
    "I kept three (b…",
    "Skipped some (e…",
    "Took a while (12 files…",
    "Left the menu (esc closes it…",
    "Kept the rest (escape hatches…",
]
WORKS = ("• Working (", "◦ Working (", "Working (")  # its status row: one line, cut at the pane's edge


@pytest.fixture
def codex() -> Runtime:
    return RUNTIMES["codex"]


def all_drawn(items: list[str], width: int, codex_wraps_at: str = "") -> list[tuple[str, str]]:
    above: list[str] = []
    says = 0  # where the item that says the state starts: before what waits to be sent
    for item in items:
        says = says if item in (QUEUED, WAITING) else len(above)
        row = item.startswith(WORKS)
        above += [*([cut(item, width)] if row else wrapped(item, width, codex_wraps_at)), ""]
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
        (["› hi", "• It shows (12s • esc to interrupt) while it works."], S.IDLE),
        (["› hi", "• Fixed (3 files) and ran the tests (42s in all)."], S.IDLE),
        *[(["› hi", f"• {said}"], S.IDLE) for said in CUT_REPLIES],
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


@pytest.mark.parametrize("said", CUT_REPLIES)
def test_a_finished_reply_that_is_cut_short_is_no_work(codex: Runtime, said: str) -> None:
    for before in ("", "• All done.\n\n  - one\n\n"):
        found = codex.classify(f"› hi\n\n{before}• {said}\n\n› draft\n\n  status")
        assert (found.state, found.rule) == (S.IDLE, None)


HEADINGS = ["Working", "Checking parse_args()", "Reviewing the diff (part 2)", "Fixing (a) and (b: c) · then more"]
ENDS = [
    "(0s • esc to interrupt)",
    "(1m 02s • esc to interrupt)",
    "(1h 00m 03s • ctrl + g to interrupt)",
    "(2m 12s • esc to interrupt) · 1 background terminal running",
    "(2m 12s • esc to stop)",
    "(2m 12s • esc: stop)",
    "(esc to stop)",
    "(esc: stop)",
]


@pytest.mark.parametrize("end", ENDS)
@pytest.mark.parametrize("heading", HEADINGS)
@pytest.mark.parametrize("bullet", ["• ", "◦ ", ""])
def test_codex_s_status_row_is_read_wherever_it_is_cut(codex: Runtime, bullet: str, heading: str, end: str) -> None:
    """One line, cut at the pane's edge (never wrapped), whatever the model called what it does."""
    row = f"{bullet}{heading} {end}"
    known = row.index(end) + (4 if end.startswith("(esc") else 3)  # "(esc", or a number and its unit
    for width in range(12, len(row) + 3):
        shown = cut(row, width)
        found = codex.classify(f"› say hi\n\n{shown}\n\n› draft\n\n  status")
        under = codex.classify(f"› say hi\n\n{shown}\n  └ make check\n    more\n\n› draft\n\n  status")
        assert (under.state, under.rule) == (found.state, found.rule), shown
        if shown == row or len(shown) - 1 >= known:
            assert (found.state, found.rule) == (S.BUSY, "working"), shown
        # Cut before that, the row says nothing for certain: its rollout does.
        hook = HookState(S.BUSY, at=0)
        screen = ScreenState(found, shown, since=1)
        assert merge(hook, screen, now=9999, busy_stale=60, busy_stale_hidden=600, turn_runs=True).state == S.BUSY
        if found.state == S.IDLE:
            assert merge(hook, screen, now=9999, busy_stale=60, busy_stale_hidden=600).state == S.IDLE


def test_an_error_quoted_in_the_draft_is_none(codex: Runtime) -> None:
    for width in WIDTHS:
        screen = "• ok\n\n" + "\n".join(wrapped("› why\n  " + SIGNED_OUT, width, "  ")) + "\n\n  status"
        assert codex.classify(screen).state == S.IDLE and codex.classify(screen).box_shown


# How each runtime's fixtures are named (the rest are Claude Code's), and how it echoes a message of the owner's.
OWN = {"codex": "CODEX_", "antigravity": "AGY_", "opencode": "OPENCODE_"}
ECHO = {"codex": "› ", "antigravity": "> ", "opencode": "  ┃  ", "claude-code": "❯ "}
# No dialog in the box's place: a draft that quotes one; a panel right above a box that stays.
WITH_BOX = {"CODEX_QUOTED_CHOICES", "AUTO_MODE_TIP"}


def dialogs_of(runtime: str) -> dict[str, str]:
    prefix = OWN.get(runtime)
    named = {n: t for n, t in vars(screens).items() if n.isupper() and isinstance(t, str) and n not in WITH_BOX}
    own = {
        n: t for n, t in named.items() if (n.startswith(prefix) if prefix else not n.startswith(tuple(OWN.values())))
    }
    return {n: t for n, t in own.items() if RUNTIMES[runtime].classify(t).state in APPROVABLE_STATES}


def test_every_shipped_runtime_says_where_its_input_box_is() -> None:
    assert {n for n, r in RUNTIMES.items() if r.layout} == set(ECHO)
    found = {n: len(dialogs_of(n)) for n in ECHO}
    assert found == {"codex": 10, "antigravity": 7, "opencode": 1, "claude-code": 40}  # a new fixture: counted here


@pytest.mark.parametrize("runtime", ECHO)
@pytest.mark.parametrize("width", WIDTHS)
def test_no_dialog_is_read_as_an_input_box(runtime: str, width: int) -> None:
    """Every dialog the tests know of a runtime with a layout, also right under a message of the owner's."""
    rt = RUNTIMES[runtime]
    assert rt.layout is not None
    said = f"{ECHO[runtime]}Plan the launch\n"
    for name, text in dialogs_of(runtime).items():
        for echoed in ("", said, f"{said}\n", f"{said}  and more\n\n"):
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


@pytest.mark.parametrize("status", ["", "\n\n  status", "\n\n  status\n  more of it"])
@pytest.mark.parametrize("blank", [0, 1, 2, 3])
def test_a_draft_that_opens_with_blank_lines_is_a_draft(codex: Runtime, blank: int, status: str) -> None:
    said = "• Done.\n\n"
    screen = f"{said}› " + "\n" * blank + ("  real text" if blank else "real text") + status
    ends = (11, 2 + blank)
    assert (codex.typed_text(screen, ends) or "").strip().endswith("real text")
    assert not codex.composer_empty(screen, ends) and not codex.composer_empty(screen)
    for y in range(3, 2 + blank):  # the cursor moved up, on one of its blank lines
        assert codex.typed_text(screen, (2, y)) and not codex.composer_empty(screen, (2, y))
    assert not codex.composer_empty(screen, (2, 2))  # moved up to its first line
    if status and blank:  # more is under that line than a footer
        assert codex.typed_text(screen, (2, 2)) and codex.typed_text(screen)
    blank_box = f"{said}› {status}"  # over its status line, or a draft: they look the same
    assert codex.composer_empty(blank_box, (2, 2)) == (not status)
    assert not codex.composer_empty(blank_box)
    assert codex.composer_empty(f"{said}› {HINT}{status}")  # its own hint says so by itself


DIM, OFF = "\x1b[2m", "\x1b[0m"
SUB_AGENT = "Viewing sub-agent — direct input is disabled"


def disabled(form: str, hint: str, width: int) -> str:
    """The first line of a box that takes no message, its hint cut at the pane's edge, with no mark."""
    hint = hint[: width - 2]
    return {
        "arrow": f"{DIM}›{OFF} {DIM}{hint}{OFF}",
        "one span": f"{DIM}› {hint}{OFF}",
        "on a fill": f"\x1b[2;48;5;236m›\x1b[0;48;5;236m \x1b[2m{hint}{OFF}",
        "sub-agent": f"\x1b[1m›{OFF} {DIM}{hint}{OFF}",
        "sub-agent, its cursor drawn": f"\x1b[1m›{OFF} \x1b[7m{hint[0]}\x1b[0;2m{hint[1:]}{OFF}",
    }[form]


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize(
    ("form", "hint"),
    [
        *[(f, h) for f in ("arrow", "one span", "on a fill") for h in ("Shutting down...", "Input disabled.")],
        ("arrow", "Answer the questions to continue."),
        ("sub-agent", SUB_AGENT),
        ("sub-agent, its cursor drawn", SUB_AGENT),
    ],
)
def test_a_box_that_takes_no_message_is_known_however_it_is_laid_out(
    codex: Runtime, form: str, hint: str, width: int
) -> None:
    quoted = "• It said:\n\n  › " + SUB_AGENT
    found = [(how, s) for how, s in all_drawn(["› say hi", quoted], width) if how.split()[1] == "draft=1"]
    assert len(found) > 10
    for how, screen in found:
        shown = screen.replace("› draft 0", disabled(form, hint, width))
        assert codex.input_disabled(shown) and not codex.composer_empty(shown), how
        if form != "one span":  # so drawn it can be a draft, dimmed with its box: not said to be empty
            assert codex.typed_text(shown) == "", how
        # Said above, or typed by the owner: no.
        draft = screen.replace("draft 0", hint[: width - 2])
        for taken in (screen, screen.replace("› draft 0", f"\x1b[1m›{OFF} {HINT}"), draft):
            assert not codex.input_disabled(taken), how


@pytest.mark.parametrize(
    "box",
    [
        f"\x1b[1m›{OFF} {DIM}Viewing{OFF} sub-agent logs",  # a draft, only partly faint
        f"\x1b[1m›{OFF} {DIM}Viewing the logs? Ask Codex{OFF}",  # another hint
        f"\x1b[1m›{OFF} fix it\n  {DIM}Viewing sub-agent{OFF}",  # not its first line
        "› 1. Viewing sub-agent",
    ],
)
def test_a_box_that_takes_messages_is_not_said_to_take_none(codex: Runtime, box: str) -> None:
    before = f"{DIM}›{OFF} {DIM}Input disabled.{OFF}\n\n• Done.\n\n"  # it was so before
    assert not codex.input_disabled(f"{before}{box}\n\n  status")


def test_what_says_a_box_takes_no_message_names_what_is_faint() -> None:
    assert SubmitConfig(box="^>(.*)", disabled=["^(>)"]).disabled == ["^(>)"]
    for bad in ("^>", "^(>"):  # no group; no pattern
        with pytest.raises(ValidationError):
            SubmitConfig(box="^>(.*)", disabled=[bad])


def test_a_draft_that_reads_like_a_dialog_is_still_a_draft(codex: Runtime) -> None:
    """Never taken for an empty box, which a message would be typed into; whether it is a dialog is not known."""
    screen = "• Done.\n\n› say: press enter to confirm\n\n  status"
    assert codex.typed_text(screen) == "say: press enter to confirm"
    assert not codex.composer_empty(screen)


@pytest.mark.parametrize("screen", ["", "• Done.", "! \n\n  status", "• Done.\n\n› \n\nout of place"])
def test_an_input_box_not_seen_for_certain_is_not_empty(codex: Runtime, screen: str) -> None:
    assert not codex.composer_empty(screen)


# --- boxes with an edge: Claude Code, Antigravity, OpenCode --------------------------------------------------


def framed(
    runtime: str, items: list[str], width: int, bar: str = "", draft: str | None = None
) -> list[tuple[str, str]]:
    """(what it is, the screen) with `items` said, over every draft, status bar and height that shows the last item."""
    above: list[str] = []
    says = 0  # where the item that says the state starts: before the lines that are none
    for item in items:
        says = says if item.startswith(("✻ Worked", "▸")) else len(above)
        above += [*wrapped(item, width, "" if runtime == "antigravity" else "  "), ""]
    out = []
    for how, screen, under in boxed(runtime, above, width, bar, draft):
        for height in HEIGHTS:
            if height >= under + len(above) - says:
                out.append((f"width={width} {how} height={height}", cropped(screen, height)))
    assert len(out) >= 12
    return out


FAILED = "● API Error: 529 Overloaded. The service is busy now, so please try the same request again in a few minutes."
DONE = "✻ Worked for 7m 4s · done 6:11 PM"
SPINNER = "✢ Misting… (22s · ↓ 1.9k tokens)"
REACHED = "▲ You've reached your Example Starter Quota quota limit. Resets Dec 21 at 10:11 PM."
GENERATING = "⣯  Generating..."
CASES = [
    ("claude-code", ["❯ hi", FAILED], "", S.ERROR),
    ("claude-code", ["❯ hi", FAILED, DONE], "", S.ERROR),
    ("claude-code", ["❯ hi", SPINNER], "", S.BUSY),
    ("claude-code", ["❯ hi", SPINNER + "\n  ⎿  Tip: ask it to plan first"], "", S.BUSY),
    ("claude-code", ["❯ hi", "● Reading the upload handler"], "esc to interrupt", S.BUSY),
    ("claude-code", [FAILED, DONE, "❯ again", SPINNER], "", S.BUSY),
    ("claude-code", [FAILED, DONE, "❯ again"], "", S.IDLE),
    ("claude-code", [FAILED, DONE, "❯ again", "● Fixed.", DONE], "", S.IDLE),
    ("claude-code", [FAILED, "❯ again", "● Fixed."], "", S.IDLE),  # stale after recovery
    ("claude-code", ["❯ why?", "● It printed this:\n\n  " + FAILED + "\n\n  and stopped.", DONE], "", S.IDLE),
    ("claude-code", ["❯ what is this\n  " + FAILED], "", S.IDLE),
    ("claude-code", ["● It says so:\n\n  " + SPINNER + "\n  esc to interrupt", DONE], "", S.IDLE),
    ("antigravity", ["> hi", REACHED], "? for shortcuts", S.ERROR),
    (
        "antigravity",
        ["> hi", REACHED + "\nUpgrade your plan: https://example.com/upgrade\nError ID: 0000"],
        "",
        S.ERROR,
    ),
    ("antigravity", ["> hi", GENERATING], "esc to cancel", S.BUSY),
    ("antigravity", ["> hi", GENERATING, "▸ Review the notes"], "  Press up to edit queued messages", S.BUSY),
    ("antigravity", ["> hi", "Some reply."], "esc to cancel   auto · Example Model", S.BUSY),
    ("antigravity", [REACHED, "> again", GENERATING], "esc to cancel", S.BUSY),
    ("antigravity", [REACHED, "> again", "Fixed."], "? for shortcuts", S.IDLE),
    ("antigravity", [REACHED, "Fixed."], "? for shortcuts", S.IDLE),  # it went on by itself
    ("antigravity", ["> what is this\n  " + REACHED, "A limit."], "? for shortcuts", S.IDLE),
    ("antigravity", ["> hi", GENERATING + "\nIt went on to say this."], "? for shortcuts", S.IDLE),
    ("antigravity", [GENERATING, "> hi", "Hello."], "? for shortcuts · 1 task(s)", S.IDLE),
    ("opencode", ["  ┃  hi", "     Thinking it over"], "   ⬝⬝⬝⬝  esc interrupt      ctrl+p commands", S.BUSY),
    ("opencode", ["  ┃  hi", "     Press esc interrupt to stop."], "   ctrl+p commands", S.IDLE),
]


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize(("runtime", "items", "bar", "state"), CASES)
def test_a_box_with_an_edge_reads_the_same_however_it_is_laid_out(
    runtime: str, items: list[str], bar: str, state: S, width: int
) -> None:
    rt = RUNTIMES[runtime]
    found = framed(runtime, items, width, bar)
    wrong = [(how, c.state.value) for how, screen in found if (c := rt.classify(screen)).state != state]
    assert wrong == []
    assert [how for how, screen in found if not rt.classify(screen).box_shown] == []
    if state == S.ERROR and runtime == "claude-code":
        said = "".join(FAILED.removeprefix("●").split())
        assert {"".join((rt.classify(screen).detail or "").split()) for _, screen in found} == {said}


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("runtime", ["claude-code", "antigravity"])
def test_an_edged_box_is_empty_only_when_nothing_is_in_it(runtime: str, width: int) -> None:
    rt = RUNTIMES[runtime]
    said = [f"{ECHO[runtime]}hi", "● Fine."]
    for how, screen in framed(runtime, said, width):
        assert not rt.composer_empty(screen), how
    for how, screen in framed(runtime, said, width, draft=""):
        assert rt.composer_empty(screen), how
    for draft in ("1. fix the login", "press enter to confirm"):
        for how, screen in framed(runtime, said, width, draft=draft):
            assert not rt.composer_empty(screen), how


def test_what_is_typed_in_a_long_draft_is_read_whole() -> None:
    draft = "\n".join(f"line {n}" for n in range(80))
    [(_, screen, _), *_] = boxed("claude-code", ["● Fine.", ""], 80, "", draft)
    typed = RUNTIMES["claude-code"].typed_in(screen)
    assert typed is not None and [line.strip() for line in typed.splitlines()] == draft.splitlines()


def test_its_own_status_line_with_rules_or_words_of_any_kind_is_no_box_and_no_reply() -> None:
    claude = RUNTIMES["claude-code"]
    rule = "─" * 40
    for bar in ("● main ✔ 3 files", f"{rule}\n  cost 1\n{rule}\n  more", "$ 12% used", "> prod", "\n\n  far below"):
        screen = f"❯ hi\n\n{FAILED}\n\n{rule}\n❯ \n{rule}\n{bar}"
        found = claude.classify(screen)
        assert (found.state, found.box_shown) == (S.ERROR, True), bar
        assert claude.composer_empty(screen), bar


@pytest.mark.parametrize(
    "screen",
    [
        "● Fine.\n\n❯ hi\n  there\n",  # echoed, and no box
        f"❯ hi\n\n● Fine.\n{'─' * 40}\n  Showing detailed transcript",  # another line's rule under it
        f"{'─' * 40}\n! \n{'─' * 40}\n  ! for shell mode",
        f"❯ \n{'─' * 40}\n  status",  # its upper rule scrolled off
    ],
)
def test_what_is_not_the_whole_box_is_not_an_empty_one(screen: str) -> None:
    assert not RUNTIMES["claude-code"].composer_empty(screen)


def test_an_error_pushed_off_the_screen_stays_by_its_hook() -> None:
    """The screen says nothing of it then; a runtime with no hook, log or link has only the screen."""
    claude = RUNTIMES["claude-code"]
    hook = apply_event(None, HookEvent(hook_event_name="StopFailure", message="API Error: 529 Overloaded"))
    assert hook is not None
    draft = "\n".join(f"line {n}" for n in range(60))
    for _, screen, _ in boxed("claude-code", ["❯ hi", "", FAILED, ""], 80, "", draft):
        for shown in (cropped(screen, 6), cropped(screen, 24)):
            found = claude.classify(shown)
            assert found.state == S.IDLE
            assert merge(hook, ScreenState(found, shown, since=hook.at), now=hook.at + 600).state == S.ERROR
