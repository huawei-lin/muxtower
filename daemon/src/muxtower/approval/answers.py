"""Answering a multiple-choice prompt all at once: Claude Code's AskUserQuestion can ask several questions,
some taking any number of options. Remote Control takes the answers as they are; in a terminal they are
keys, one question at a time, each step read back from the screen before the next:

    ←  ☐ Fruit  ☐ Size  ✔ Submit  →         a tab per question, then a review
    Which fruits do you like?
    ❯ 1. [ ] Apple                          a multi-select option: Enter ticks it
      2. [ ] Banana
      3. [ ] Type something
         Next                               …and this goes on (Submit, when it is the only question)
    Which size?
    ❯ 1. Small                              a single choice: Enter picks it and goes on
    Ready to submit your answers?
    ❯ 1. Submit answers

The owner's own words go into the list's last row ("Type something else"), which takes what is typed while the cursor
is on it; in a multi-select that ticks it. They are read back from the screen before the one Enter that sends them.
Between that reading and the Enter the dialog may still close by itself: what cannot be ruled out from outside.
"""

import re
import time
from collections.abc import Callable

from muxtower.errors import Conflict, Invalid
from muxtower.matching import TIMED_OUT
from muxtower.runtimes.models import PendingQuestion
from muxtower.runtimes.spec import Menu, Runtime, Step
from muxtower.terminal.as_sent import as_sent

STEP_SECONDS = 4.0  # how long one step may take to show on screen
POLL_SECONDS = 0.15
SUBMIT = "Submit answers"
TYPED_CHARS = 500  # of the owner's own answer: Claude Code 2.1.356 shows as many whole, typed or pasted
NOT_SENT = "typed, but not sent: finish it in the terminal"
# Under a multi-select question's options (Submit when it is the only question). A tuple: `in` is exact (a str
# would test for a substring), `endswith` takes each.
DONE: tuple[str, ...] = ("Next", "Submit")


def check_answers(
    questions: list[PendingQuestion], answers: list[list[str]], typed: list[str | None] | None = None
) -> list[list[str]]:
    """The labels picked for each question, checked against what it offers. A question the owner answers in their own
    words (`typed`, checked: `check_typed`) needs none, and takes some only where it takes several answers."""
    if not questions:
        raise Conflict("this prompt's questions are not known: pick an option")
    if len(answers) != len(questions):
        raise Invalid(f"answer each of the {len(questions)} questions")
    checked = []
    for number, (question, picked) in enumerate(zip(questions, answers, strict=True)):
        own = typed is not None and typed[number] is not None
        picked = list(dict.fromkeys(picked))
        offered = {o.label for o in question.options}
        if not picked and not own:
            raise Invalid(f"pick an answer to {question.question!r}")
        if len(picked) + own > 1 and not question.multi_select:
            raise Invalid(f"{question.question!r} takes one answer")
        if unknown := [label for label in picked if label not in offered]:
            raise Invalid(f"{question.question!r} offers no {unknown[0]!r}")
        checked.append(picked)
    return checked


def check_typed(questions: list[PendingQuestion], typed: list[str | None]) -> list[str | None]:
    """The owner's own answers as they are typed: one line each, never cut or joined without a word."""
    if len(typed) != len(questions):
        raise Invalid(f"say for each of the {len(questions)} questions what is typed, or null")
    checked: list[str | None] = []
    for question, raw in zip(questions, typed, strict=True):
        if raw is None:
            checked.append(None)
            continue
        if not question.free_text:
            raise Invalid(f"{question.question!r} takes only the answers it offers")
        text = as_sent(raw).strip()
        if not text:
            raise Invalid(f"the answer to {question.question!r} is empty")
        if len(text.splitlines()) > 1 or "\t" in text:
            raise Invalid("an answer is one line, without tabs")
        if len(text) > TYPED_CHARS:
            raise Invalid(f"an answer takes at most {TYPED_CHARS} characters")
        checked.append(text)
    return checked


# A numbered choice's line, its cursor left out: its checkbox (a multi-select's), its words.
_ROW = re.compile(r"[\s❯]*\d+\.\s+(\[.\]\s*)?(\S.*)$")


def _plain(label: str) -> str:
    return re.sub(r"^\[.\]\s*", "", label).strip()  # a multi-select option's box: [ ] or [✔]


def find(menu: Menu, label: str) -> int | None:
    """Where an option is in a menu read off the screen, whose labels may run on into the description
    (`parse_menu` joins its lines)."""
    plains = [_plain(o.label) for o in menu.options]
    exact = next((i for i, p in enumerate(plains) if p == label), None)
    return exact if exact is not None else next((i for i, p in enumerate(plains) if p.startswith(f"{label} ")), None)


def done_at(menu: Menu) -> int | None:
    """Where a multi-select's own row (Next, or Submit) is: a choice of its own, or the end of the option above it.
    From the end: the row is under every option, and an option's own label may end in "Next" or "Submit"."""
    return next((i for i in reversed(range(len(menu.options))) if _plain(menu.options[i].label).endswith(DONE)), None)


def _own_done(menu: Menu) -> int | None:
    """The list's own Next or Submit: a choice of exactly that word, without a checkbox; None unless there is one."""
    rows = [i for i, option in enumerate(menu.options) if option.label in DONE]
    return rows[0] if len(rows) == 1 else None


def _bare(text: str) -> str:
    """Text as it is compared with the screen, which wraps it anywhere: without its spaces."""
    return re.sub(r"\s+", "", text)


class TerminalAnswers:
    """`write`: types text into the pane (keys or a paste, `terminal/as_sent.py`), never an Enter."""

    def __init__(
        self, runtime: Runtime, read: Callable[[], str], send: Callable[[list[Step]], None],
        write: Callable[[str], None], sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:  # fmt: skip
        self.runtime, self.read, self.send, self.write, self.sleep, self.clock = (
            runtime,
            read,
            send,
            write,
            sleep,
            clock,
        )
        self.shown = ""  # the screen as it was when keys were last sent

    def _settled(self, ready: Callable[[str, Menu | None], bool]) -> Menu | None | bool:
        """The menu on screen (None: none) once it has changed since the last keys, is drawn (the same on two reads
        in a row: keys show over several frames) and `ready` holds; False on timeout."""
        until = self.clock() + STEP_SECONDS
        before = None
        while True:
            text = self.read()
            settled, before = text == before, text
            if settled and text != self.shown:
                menu = self.runtime.parse_menu(text)
                if ready(text, menu):
                    self.shown = text
                    return menu
            if self.clock() >= until:
                return False
            self.sleep(POLL_SECONDS)

    def _menu(self, ready: Callable[[Menu], bool]) -> Menu | None:
        found = self._settled(lambda _, menu: menu is not None and ready(menu))
        return found if isinstance(found, Menu) else None

    def _move(self, menu: Menu, index: int) -> list[Step]:
        keys = self.runtime.config.approve
        return [Step(key=keys.down_key if index > menu.cursor else keys.up_key)] * abs(index - menu.cursor)

    def _press(self, menu: Menu, index: int) -> None:
        self.send([*self._move(menu, index), Step(key=self.runtime.config.approve.confirm_key)])

    def _label(self, question: PendingQuestion, menu: Menu, index: int) -> str:
        label = menu.options[index].label
        return _plain(label) if question.multi_select else label

    def _row(self, question: PendingQuestion, menu: Menu, alike: bool) -> int | None:
        """The one empty row for the owner's own words in this question's list, told by its words, never its place.
        None: not this question's list (all it offers shows, and its own words too where another offers the same,
        `alike`), or no such row, or two, or one that holds text already."""
        offered = [find(menu, o.label) for o in question.options]
        if None in offered or (alike and not self._says(question, self.read())):
            return None
        rows = [
            i for i in range(len(menu.options))
            if i not in offered and self.runtime.is_free_text(self._label(question, menu, i))
        ]  # fmt: skip
        return rows[0] if len(rows) == 1 else None

    def _type(self, question: PendingQuestion, text: str, alike: bool, stuck: Conflict) -> Menu:
        """Types `text` into the question's own row and reads it back; the menu it then shows. Sends no Enter: what
        is there is the owner's to finish when anything is not as it should be."""

        def empty(menu: Menu) -> bool:
            return self._row(question, menu, alike) is not None

        menu = self._menu(empty)
        at = self._row(question, menu, alike) if menu is not None else None
        if menu is None or at is None:
            raise stuck
        if at != menu.cursor:
            self.send(self._move(menu, at))
            menu = self._menu(lambda m: self._row(question, m, alike) == m.cursor)
            if menu is None:
                raise stuck
        self.write(text)
        wanted = _bare(text)
        menu = self._menu(lambda m: _bare(self._label(question, m, m.cursor)) == wanted)
        if menu is None:
            raise Conflict(NOT_SENT)
        return menu

    def _on_done(self, text: str, screen: str) -> bool:
        """Whether the cursor is on the list's own Next or Submit and the row of the owner's words still reads `text`.
        That row has no number, so there is no menu to parse there: the list is read as if the cursor were on the
        choice above it, whichever numbered line that is (a wrapped answer may hold one that looks numbered)."""
        lines = screen.rstrip().splitlines()
        glyph = self.runtime.config.menu.cursor
        at = next((i for i in reversed(range(len(lines))) if lines[i].lstrip().startswith(glyph)), None)
        if at is None or lines[at].replace(glyph, "", 1).strip() not in DONE:
            return False
        column = lines[at].index(glyph)
        lines[at] = lines[at].replace(glyph, " " * len(glyph), 1)
        for i in reversed(range(at)):
            line = lines[i]
            if _ROW.match(line) and not line[: column + len(glyph)].strip():
                moved = [*lines[:i], line[:column] + glyph + line[column + len(glyph) :], *lines[i + 1 :]]
                menu = self.runtime.parse_menu("\n".join(moved))
                if menu is not None and _bare(_plain(menu.options[menu.cursor].label)) == _bare(text):
                    return _own_done(menu) is not None
        return False

    def _says(self, question: PendingQuestion, screen: str) -> bool:
        """Whether the question's own words are on screen, wrapped as they may be."""
        return _bare(question.question) in _bare(screen.replace("│", ""))

    def _closed(self, screen: str) -> bool | None:
        """Whether the input box is back, the dialog closed; None when the screen is empty or that cannot be told:
        then nothing is gone."""
        lines = screen.rstrip().splitlines()
        box = self.runtime.box_at(lines)
        return None if not lines or box is TIMED_OUT else box is not None

    def _typed_gone(self, question: PendingQuestion, text: str, screen: str, worded: bool) -> bool:
        """Whether the question typed into has left the screen. Its own list is what counts: all it offers, and a row
        of none of those that reads `text`. Another question may offer that very word. `worded`: its words were on
        screen before the Enter, so without them it is gone (the next may offer the same and `text` too)."""
        closed = self._closed(screen)
        if closed is not False:
            return closed is True
        if worded and not self._says(question, screen):
            return True
        menu = self.runtime.parse_menu(screen)
        if menu is not None:
            offered = [find(menu, o.label) for o in question.options]
            rows = [i for i in range(len(menu.options)) if i not in offered]
            if None not in offered and any(_bare(self._label(question, menu, i)) == _bare(text) for i in rows):
                return False
        return not self._on_done(text, screen)

    def _left(self, question: PendingQuestion, text: str, worded: bool) -> None:
        """Waits until the question typed into is gone (the next, the review, or the dialog closed)."""
        before = self.shown
        if self._settled(lambda screen, _: self._typed_gone(question, text, screen, worded)) is False:
            raise Conflict(NOT_SENT)
        self.shown = before  # the next step reads this same screen

    def _ticked_gone(self, question: PendingQuestion, screen: str, worded: bool) -> bool:
        """Whether a multi-select asked alone has left the screen with no review: no row with a checkbox reads one of
        its options any more (its first line, when it wraps; a short pane shows only some), nor any "Submit answers".
        `worded` as in `_typed_gone`."""
        closed = self._closed(screen)
        if closed is not False:
            return closed is True
        rows = [row for line in screen.splitlines() if (row := _ROW.match(line)) is not None]
        if any(_bare(row.group(2)) == _bare(SUBMIT) for row in rows):
            return False  # a review not read as one
        if worded and not self._says(question, screen):
            return True
        shown = [_bare(row.group(2)) for row in rows if row.group(1)]
        return not any(_bare(o.label).startswith(line) for o in question.options for line in shown)

    def _review(self, only: PendingQuestion | None, worded: bool) -> Menu | None:
        """The review's menu. `only`: the one question asked, a multi-select, which its Submit may answer at once
        (Claude Code 2.1.356) or bring to a review (older builds); None once it is gone without one."""

        def ready(screen: str, menu: Menu | None) -> bool:
            if menu is not None and find(menu, SUBMIT) is not None:
                return True
            return only is not None and self._ticked_gone(only, screen, worded)

        found = self._settled(ready)
        if found is False:
            raise Conflict("the answers were not offered for submitting: finish in the terminal")
        return found if isinstance(found, Menu) and find(found, SUBMIT) is not None else None

    def run(
        self, questions: list[PendingQuestion], answers: list[list[str]], typed: list[str | None] | None = None
    ) -> None:
        own = typed or [None] * len(questions)
        worded = False  # the last question's own words showed before the Enter that answered it
        lists = [tuple(o.label for o in q.options) for q in questions]
        for number, (question, labels, text) in enumerate(zip(questions, answers, own, strict=True), 1):
            stuck = Conflict(f"could not answer question {number} on screen: finish it in the terminal")
            for label in labels:

                def offers(m: Menu, label: str = label) -> bool:
                    return find(m, label) is not None

                menu = self._menu(offers)
                if menu is None:
                    raise stuck
                self._press(menu, find(menu, label) or 0)
            if text is not None:
                menu = self._type(question, text, lists.count(lists[number - 1]) > 1, stuck)
                worded = self._says(question, self.shown)
                if not question.multi_select:
                    self._press(menu, menu.cursor)
                else:  # Enter on its row would only move on: go to Next or Submit, look again, then one Enter
                    at = _own_done(menu)
                    if at is None:
                        raise Conflict(NOT_SENT)
                    self.send(self._move(menu, at))
                    if self._settled(lambda screen, _, text=text: self._on_done(text, screen)) is False:  # type: ignore[misc]
                        raise Conflict(NOT_SENT)
                    self.send([Step(key=self.runtime.config.approve.confirm_key)])
                self._left(question, text, worded)
            elif question.multi_select:  # the list's own row under its options: Next, or Submit
                menu = self._menu(lambda m: done_at(m) is not None)
                at = done_at(menu) if menu is not None else None
                if menu is None or at is None:
                    raise stuck
                worded = self._says(question, self.shown)
                # A row read as its own choice; one joined to the option above it (an older reading) sits under it.
                self._press(menu, at if _plain(menu.options[at].label) in DONE else at + 1)
        if len(questions) > 1 or questions[0].multi_select:  # a review; a single choice is done once picked
            menu = self._review(questions[0] if len(questions) == 1 else None, worded)
            if menu is None:
                return
            review = _bare(self.shown)
            if any(text is not None and _bare(text) not in review for text in own):
                raise Conflict("the review does not show what was typed: check and submit it in the terminal")
            self._press(menu, find(menu, SUBMIT) or 0)
