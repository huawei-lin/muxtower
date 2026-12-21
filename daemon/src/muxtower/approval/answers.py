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
"""

import re
import time
from collections.abc import Callable

from muxtower.errors import Conflict, Invalid
from muxtower.runtimes.models import AgentState, PendingQuestion
from muxtower.runtimes.spec import Menu, Runtime, Step

STEP_SECONDS = 4.0  # how long one step may take to show on screen
POLL_SECONDS = 0.15
SUBMIT = "Submit answers"
SUBMIT_LABELS = (SUBMIT, "Submit")
# Under a multi-select question's options (Submit when it is the only question). A tuple: `in` is exact (a str
# would test for a substring), `endswith` takes each.
DONE: tuple[str, ...] = ("Next", "Submit")


def check_answers(questions: list[PendingQuestion], answers: list[list[str]]) -> list[list[str]]:
    """The labels picked for each question, checked against what it offers."""
    if not questions:
        raise Conflict("this prompt's questions are not known: pick an option")
    if len(answers) != len(questions):
        raise Invalid(f"answer each of the {len(questions)} questions")
    checked = []
    for question, picked in zip(questions, answers, strict=True):
        picked = list(dict.fromkeys(picked))
        offered = {o.label for o in question.options}
        if not picked:
            raise Invalid(f"pick an answer to {question.question!r}")
        if len(picked) > 1 and not question.multi_select:
            raise Invalid(f"{question.question!r} takes one answer")
        if unknown := [label for label in picked if label not in offered]:
            raise Invalid(f"{question.question!r} offers no {unknown[0]!r}")
        checked.append(picked)
    return checked


def _plain(label: str) -> str:
    return re.sub(r"^\[.\]\s*", "", label).strip()  # a multi-select option's box: [ ] or [✔]


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text)


def find(menu: Menu, label: str) -> int | None:
    """Where an option is in a menu read off the screen, whose labels may run on into the description
    (`parse_menu` joins its lines) or gain/lose spaces across terminal line-wraps."""
    plains = [_plain(o.label) for o in menu.options]
    exact = next((i for i, p in enumerate(plains) if p == label), None)
    if exact is not None:
        return exact
    prefixed = next((i for i, p in enumerate(plains) if p.startswith(f"{label} ")), None)
    if prefixed is not None:
        return prefixed
    want = _compact(label)
    if not want:
        return None
    compact_exact = next((i for i, p in enumerate(plains) if _compact(p) == want), None)
    if compact_exact is not None:
        return compact_exact
    return next((i for i, p in enumerate(plains) if _compact(p).startswith(want)), None)


def done_at(menu: Menu) -> int | None:
    """Where a multi-select's own row (Next, or Submit) is: a choice of its own, or the end of the option above it.
    From the end: the row is under every option, and an option's own label may end in "Next" or "Submit"."""
    return next((i for i in reversed(range(len(menu.options))) if _plain(menu.options[i].label).endswith(DONE)), None)


class TerminalAnswers:
    def __init__(
        self, runtime: Runtime, read: Callable[[], str], send: Callable[[list[Step]], None],
        sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
    ) -> None:  # fmt: skip
        self.runtime, self.read, self.send, self.sleep, self.clock = runtime, read, send, sleep, clock
        self.shown = ""  # the screen as it was when keys were last sent

    def _menu(self, ready: Callable[[Menu], bool]) -> Menu | None:
        """The menu on screen once it has changed since the last keys, is drawn (the same on two reads in a
        row: keys show over several frames) and `ready` holds; None on timeout."""
        until = self.clock() + STEP_SECONDS
        before = None
        while True:
            text = self.read()
            settled, before = text == before, text
            menu = self.runtime.parse_menu(text) if settled and text != self.shown else None
            if menu is not None and ready(menu):
                self.shown = text
                return menu
            if self.clock() >= until:
                return None
            self.sleep(POLL_SECONDS)

    def _press(self, menu: Menu, index: int, key: str | None = None) -> None:
        keys = self.runtime.config.approve
        move = keys.down_key if index > menu.cursor else keys.up_key
        self.send([Step(key=move)] * abs(index - menu.cursor) + [Step(key=key or keys.confirm_key)])

    def _submit_or_done(self) -> None:
        """Confirm a review screen if the TUI shows one (Claude Code's "Submit answers"), or succeed once the
        dialog closes on its own (runtimes that submit directly on the last question)."""
        until = self.clock() + STEP_SECONDS
        before = None
        while True:
            text = self.read()
            settled, before = text == before, text
            if settled and text != self.shown:
                menu = self.runtime.parse_menu(text)
                if menu is not None:
                    for submit_label in SUBMIT_LABELS:
                        if (idx := find(menu, submit_label)) is not None:
                            self.shown = text
                            self._press(menu, idx)
                            return
                if menu is None and self.runtime.classify(text).state != AgentState.NEEDS_ANSWER:
                    self.shown = text
                    return
            if self.clock() >= until:
                raise Conflict("the answers were not offered for submitting: finish in the terminal")
            self.sleep(POLL_SECONDS)

    def run(self, questions: list[PendingQuestion], answers: list[list[str]]) -> None:
        keys = self.runtime.config.approve
        separate_toggle = bool(keys.toggle_key and keys.toggle_key != keys.confirm_key)
        for number, (question, labels) in enumerate(zip(questions, answers, strict=True), 1):
            stuck = Conflict(f"could not answer question {number} on screen: finish it in the terminal")
            pick_key = keys.toggle_key if question.multi_select and keys.toggle_key else keys.confirm_key
            for label in labels:

                def offers(m: Menu, label: str = label) -> bool:
                    return find(m, label) is not None

                menu = self._menu(offers)
                if menu is None:
                    raise stuck
                idx = find(menu, label)
                if idx is None:
                    raise stuck
                self._press(menu, idx, key=pick_key)
            if question.multi_select:
                if separate_toggle:
                    # Wait for the last toggle to settle, then confirm the question (or its Next/Submit row).
                    def settled(m: Menu, last: str = labels[-1]) -> bool:
                        return find(m, last) is not None

                    menu = self._menu(settled)
                    if menu is None:
                        raise stuck
                    at = done_at(menu)
                    if at is None:
                        self.send([Step(key=keys.confirm_key)])
                        continue
                else:
                    menu = self._menu(lambda m: done_at(m) is not None)
                    at = done_at(menu) if menu is not None else None
                if menu is None or at is None:
                    raise stuck
                # A row read as its own choice; one joined to the option above it (an older reading) sits under it.
                self._press(menu, at if _plain(menu.options[at].label) in DONE else at + 1)
        if len(questions) > 1 or questions[0].multi_select:  # a review; a single choice is done once picked
            self._submit_or_done()
