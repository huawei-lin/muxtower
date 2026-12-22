"""The owner's own answer to a question, typed into Claude Code's last row: found by its words, read back, and sent
with one Enter, or left there. The dialog is drawn as 2.1.356 draws it (seen in a throwaway pane; words made up)."""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.agent_text import questions_id, questions_of
from muxtower.approval.answers import TYPED_CHARS, TerminalAnswers, check_answers, check_typed
from muxtower.errors import Conflict, Invalid
from muxtower.runtimes.models import PendingQuestion, QuestionOption
from muxtower.runtimes.spec import Step, load_runtimes
from tests import screens
from tests.fakes import FakeTmux

CLAUDE = load_runtimes(None)["claude-code"]
EMPTY = "Type something else"
LONG = (
    "先给一碗切好的水果，再配一小杯酸奶；如果没有酸奶，就换成温牛奶，不要加糖，也不要放在冰箱里太久。 Then a biscuit."
)


def question(text: str, header: str, labels: list[str], multi: bool = False) -> PendingQuestion:
    options = [QuestionOption(label=label, description=f"About {label}") for label in labels]
    return PendingQuestion(question=text, header=header, multi_select=multi, options=options, free_text=True)


SNACK = question("Which snack should the demo menu show?", "Snack", ["Apple", "Banana", "Cherry"])
SIZES = question("Which sizes?", "Size", ["Small", "Large"], multi=True)


def cells(text: str) -> int:
    return sum(2 if ord(c) > 0x2E7F else 1 for c in text)


def wrapped(text: str, width: int) -> list[str]:
    """At spaces, and between any two wide characters, as the agent wraps."""
    lines = [""]
    for word in text.replace(" ", " \0").split("\0"):
        pieces = list(word) if any(ord(c) > 0x2E7F for c in word) else [word]
        for piece in pieces:
            if cells(lines[-1] + piece.rstrip()) > width and lines[-1]:
                lines[-1] = lines[-1].rstrip()
                lines.append("")
            lines[-1] += piece
    return lines


class Dialog:
    def __init__(self, questions: list[PendingQuestion], width: int = 100, empty: str = EMPTY) -> None:
        self.questions, self.width, self.empty = questions, width, empty
        self.tab = self.cursor = 0
        self.ticked: list[set[str]] = [set() for _ in questions]
        self.typed = ["" for _ in questions]
        self.sent: list[list[str]] = [[] for _ in questions]
        self.done = False
        self.keys: list[str] = []
        self.deaf: set[str] = set()  # keys it does not take
        self.takes = lambda text: text  # what of a typed text lands in the row
        self.closes_on_text = False
        self.batches: list[list[str]] = []
        self.stays = False  # its Submit does nothing
        self.done_label = ""
        self.after = ""  # what shows once answered, instead of the input box
        self.on_done: Callable[[], None] = lambda: None  # as the cursor reaches Next or Submit
        self.box = ""  # the input box, once closed
        self.review_cut = False
        self.reviews_one = False  # an older build: one multi-select alone is reviewed too

    def key(self, step: Step) -> None:
        assert step.key is not None  # words go through `write`
        self.keys.append(step.key)
        if step.key in self.deaf or self.done:
            return
        if self.tab == len(self.questions):
            if step.key == "Enter":
                self.done = True
            return
        q = self.questions[self.tab]
        last = len(q.options) + (1 if q.multi_select else 0)
        if step.key in ("Down", "Up"):
            self.cursor = min(max(self.cursor + (1 if step.key == "Down" else -1), 0), last)
            if self.cursor > len(q.options):
                self.on_done()
        elif self.cursor < len(q.options):
            label = q.options[self.cursor].label
            if q.multi_select:
                self.ticked[self.tab] ^= {label}
            else:
                self._next([label])
        elif q.multi_select and self.cursor == len(q.options):
            self.cursor += 1  # Enter on its row only goes on to Next
        elif q.multi_select and not self.stays:
            own = [self.typed[self.tab]] if self.typed[self.tab] else []
            self._next([o.label for o in q.options if o.label in self.ticked[self.tab]] + own)
        elif not q.multi_select and self.typed[self.tab]:
            self._next([self.typed[self.tab]])

    def _next(self, answers: list[str]) -> None:
        self.sent[self.tab] = answers
        self.tab, self.cursor = self.tab + 1, 0
        self.done = len(self.questions) == 1 and not self.reviews_one

    def write(self, text: str) -> None:
        self.keys.append("<text>")
        if self.closes_on_text:
            self.done, self.box = True, text
        elif not self.done and self.cursor == len(self.questions[self.tab].options):
            self.typed[self.tab] += self.takes(text)

    def screen(self) -> str:
        rule = "─" * self.width
        if self.done and self.after:
            return self.after
        if self.done:
            return f"● Answered:\n  4. {self.box or self.typed[-1]}\n{rule}\n❯ {self.box}\n{rule}\n  ? for shortcuts"
        head = "  Ask  " + "   ".join(q.header or "" for q in self.questions) + "   Submit"
        out = [
            "● I have a question.",
            rule,
            head if len(self.questions) > 1 else f"  Ask · {self.questions[0].header}",
            "",
        ]
        if self.tab == len(self.questions):
            for q, said in zip(self.questions, self.sent, strict=True):
                shown = ", ".join(said)
                rows = wrapped(shown[:12] + "…" if self.review_cut else shown, self.width - 12)
                out += [f"  {(q.header or '') + ':':8}{rows[0]}", *(" " * 10 + r for r in rows[1:])]
            return "\n".join(
                [*out, "", "  ❯ 1. Submit answers", "    2. Cancel", "", "  enter to select · esc to cancel"]
            )
        q = self.questions[self.tab]
        out += [f"  {line}" for line in wrapped(q.question, self.width - 4)]
        deep = 11 if q.multi_select else 7
        rows = [(o.label, o.label in self.ticked[self.tab], o.description) for o in q.options]
        rows.append((self.typed[self.tab] or self.empty, bool(self.typed[self.tab]), None))
        for i, (label, on, about) in enumerate(rows):
            box = ("[✔] " if on else "[ ] ") if q.multi_select else ""
            lines = wrapped(label, self.width - deep - 2)
            out.append(f"  {'❯' if self.cursor == i else ' '} {i + 1}. {box}{lines[0]}")
            out += [" " * deep + line for line in [*lines[1:], *([about] if about else [])]]
        if q.multi_select:
            done = self.done_label or ("Next" if len(self.questions) > 1 else "Submit")
            out.append(f"  {'❯' if self.cursor == len(rows) else ' '}    {done}")
        return "\n".join([*out, "", "  ↑/↓ to navigate · enter to submit · esc to cancel"])


def answer(dialog: Dialog, answers: list[list[str]], typed: list[str | None]) -> None:
    def send(steps: list[Step]) -> None:
        dialog.batches.append([s.key or "" for s in steps])
        for step in steps:
            dialog.key(step)

    ticks = iter(range(10_000))
    TerminalAnswers(
        CLAUDE, dialog.screen, send, dialog.write,
        sleep=lambda _: None, clock=lambda: next(ticks) * 0.1,
    ).run(dialog.questions, answers, typed)  # fmt: skip


@pytest.mark.parametrize("width", [60, 100, 160])
@pytest.mark.parametrize("text", ["2 plums, not now", LONG, "y" * TYPED_CHARS, "/plum", "温牛奶🍐" * 60])
def test_a_typed_answer_is_sent_word_for_word(width: int, text: str) -> None:
    dialog = Dialog([SNACK], width)
    answer(dialog, [[]], [text])
    assert dialog.done and dialog.sent == [[text]] and dialog.keys == ["Down"] * 3 + ["<text>", "Enter"]


def test_several_questions_mix_words_and_picks_and_the_review_shows_them() -> None:
    dialog = Dialog([SNACK, SIZES, SNACK.model_copy(update={"question": "And after dinner?", "header": "Later"})], 60)
    answer(dialog, [[], ["Large"], ["Banana"]], [LONG, "medium", None])
    assert dialog.done and dialog.sent == [[LONG], ["Large", "medium"], ["Banana"]]
    alone = Dialog([SIZES])
    answer(alone, [["Small"]], ["plum jam"])
    assert alone.done and alone.sent == [["Small", "plum jam"]] and alone.keys[-1] == "Enter"
    older = Dialog([SIZES])
    older.reviews_one = True
    answer(older, [["Small"]], ["plum jam"])
    assert older.done and older.sent == [["Small", "plum jam"]]


def test_one_multi_select_alone_is_answered_by_its_submit() -> None:
    """2.1.356 shows no review for it: the box is back, which was taken for an answer that never went."""
    dialog = Dialog([SIZES])
    answer(dialog, [["Small", "Large"]], [None])
    assert dialog.done and dialog.sent == [["Small", "Large"]]


def test_an_older_build_s_words_for_the_row_are_known_too() -> None:
    for empty in ("Type something", "Type something."):
        dialog = Dialog([SNACK], empty=empty)
        answer(dialog, [[]], ["fig"])
        assert dialog.sent == [["fig"]]


def refused(dialog: Dialog, typed: list[str | None], answers: list[list[str]] | None = None) -> str:
    with pytest.raises(Conflict) as stopped:
        answer(dialog, answers or [[] for _ in dialog.questions], typed)
    return str(stopped.value)


def test_the_row_is_never_guessed() -> None:
    for empty in ("Type something else entirely", "Say: Type something else", "Other"):
        dialog = Dialog([SNACK], empty=empty)
        assert "question 1" in refused(dialog, ["fig"])
        assert dialog.keys == []
    twice = Dialog([SNACK])
    twice.questions = [SNACK.model_copy(update={"options": [*SNACK.options, QuestionOption(label="Type something")]})]
    asked = [SNACK]  # what the hook told offers no such label: two rows could be the one
    with pytest.raises(Conflict):
        TerminalAnswers(CLAUDE, twice.screen, lambda s: [twice.key(k) for k in s] and None, twice.write,
                        sleep=lambda _: None, clock=iter(range(100)).__next__).run(asked, [[]], ["fig"])  # fmt: skip
    assert twice.keys == []


def test_an_offered_label_that_reads_like_the_row_is_not_it() -> None:
    offered = SNACK.model_copy(update={"options": [QuestionOption(label="Type something"), *SNACK.options]})
    dialog = Dialog([offered])
    answer(dialog, [[]], ["fig"])
    assert dialog.sent == [["fig"]]


def test_a_row_that_holds_text_is_not_added_to() -> None:
    dialog = Dialog([SNACK])
    dialog.typed = ["half a tho"]
    assert "question 1" in refused(dialog, ["fig"]) and dialog.keys == []


def test_another_list_of_as_many_questions_is_not_typed_into() -> None:
    dialog = Dialog([question("Which drink?", "Drink", ["Tea", "Milk", "Water"])])
    with pytest.raises(Conflict, match="question 1"):
        TerminalAnswers(CLAUDE, dialog.screen, lambda s: [dialog.key(k) for k in s] and None, dialog.write,
                        sleep=lambda _: None, clock=iter(range(100)).__next__).run([SNACK], [[]], ["fig"])  # fmt: skip
    assert dialog.keys == []


def test_questions_with_the_same_options_are_told_apart_by_their_words() -> None:
    first = question("How many before the meal, counting the small ones as well?", "Before", ["One", "Two"])
    second = question("How many after the meal, counting the small ones as well?", "After", ["One", "Two"])
    dialog = Dialog([first, second], 40)  # their words wrap
    answer(dialog, [[], []], ["three", "none"])
    assert dialog.sent == [["three"], ["none"]]
    ahead = Dialog([first, second])
    ahead.tab = 1  # the owner went on in the terminal
    assert "question 1" in refused(ahead, ["three", None], [[], ["One"]]) and ahead.keys == []


@pytest.mark.parametrize("lands", [lambda t: "", lambda t: t[:-1], lambda t: t + "x", lambda t: "[Pasted text #1]"])
def test_text_that_does_not_read_back_is_left_without_enter(lands) -> None:  # type: ignore[no-untyped-def]
    dialog = Dialog([SNACK])
    dialog.takes = lands
    assert refused(dialog, ["fig jam"]) == "typed, but not sent: finish it in the terminal"
    assert "Enter" not in dialog.keys


def test_a_number_where_the_text_wraps_is_still_the_same_answer() -> None:
    for width in range(50, 80):
        dialog = Dialog([SNACK], width)
        text = "fresh pears cut into eight thin slices and then a cup of 2. something warm to drink"
        answer(dialog, [[]], [text])
        assert dialog.sent == [[text]]


def test_a_dialog_that_closes_before_the_enter_gets_none() -> None:
    dialog = Dialog([SNACK])
    dialog.closes_on_text = True
    assert "not sent" in refused(dialog, ["fig"])
    assert "Enter" not in dialog.keys and dialog.box == "fig"  # left in the box, for the owner


def test_an_enter_not_taken_is_said_and_not_repeated() -> None:
    for questions in ([SNACK], [SIZES]):
        dialog = Dialog(questions)
        dialog.deaf = {"Enter"}
        assert "not sent" in refused(dialog, ["fig"]) and dialog.keys.count("Enter") == 1


def test_a_review_that_does_not_show_it_is_not_submitted() -> None:
    dialog = Dialog([SNACK, SIZES])
    dialog.review_cut = True
    assert "review" in refused(dialog, ["fig compote with cream", None], [[], ["Small"]]) and not dialog.done


def test_what_may_be_typed() -> None:
    assert check_typed([SNACK, SIZES], ["  fig \x1b[201~jam\x07 ", None]) == ["fig jam", None]
    for bad in ("", " \x07 ", "a\nb", "a\rb", "a\tb", "a\u2028b", "x" * (TYPED_CHARS + 1)):
        with pytest.raises(Invalid):
            check_typed([SNACK], [bad])
    with pytest.raises(Invalid, match="each of the 2"):
        check_typed([SNACK, SIZES], ["fig"])
    with pytest.raises(Invalid, match="only the answers it offers"):
        check_typed([SNACK.model_copy(update={"free_text": False})], ["fig"])


def test_labels_stay_strict_beside_words() -> None:
    assert check_answers([SNACK, SIZES], [[], ["Small"]], ["fig", "medium"]) == [[], ["Small"]]
    with pytest.raises(Invalid, match="takes one answer"):
        check_answers([SNACK], [["Apple"]], ["fig"])
    with pytest.raises(Invalid, match="offers no 'Aple'"):  # never typed as the owner's words
        check_answers([SNACK], [["Aple"]])
    with pytest.raises(Invalid, match="pick an answer"):
        check_answers([SNACK], [[]], [None])


def test_a_prompt_s_id_is_its_questions() -> None:
    asked = {"questions": [{"question": "Which?", "options": [{"label": "A"}, {"label": "B"}]}]}
    other = {"questions": [{"question": "Which?", "options": [{"label": "A"}, {"label": "C"}]}]}
    assert questions_id(questions_of(asked)) == questions_id(questions_of(asked)) != questions_id(questions_of(other))
    assert questions_id([]) is None


def test_over_http_words_go_only_to_the_prompt_they_were_written_for(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path,
    caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    made = client.post("/v1/sessions", json={"runtime": "claude", "cwd": str(tmp_path)}, headers=auth)
    session = made.json()["id"]
    pane = next(iter(tmux.panes.values()))
    hook = {"Authorization": f"Bearer {pane.env['MUXTOWER_HOOK_TOKEN']}", "X-Muxtower-Session": session}
    dialog = Dialog([SNACK])

    def asks(q: PendingQuestion, event: str = "PreToolUse") -> dict[str, Any]:
        told = {"question": q.question, "header": q.header, "options": [{"label": o.label} for o in q.options]}
        body = {"hook_event_name": event, "tool_name": "AskUserQuestion", "tool_input": {"questions": [told]}}
        assert client.post("/v1/hooks/claude-code", json=body, headers=hook).status_code == 200
        pending: dict[str, Any] = client.get(f"/v1/sessions/{session}", headers=auth).json()["pending"]
        return pending

    monkeypatch.setattr(tmux, "capture", lambda *_, **__: dialog.screen())
    monkeypatch.setattr(tmux, "send_key", lambda _, key: dialog.key(Step(key=key)))
    monkeypatch.setattr(tmux, "send_text", lambda _, text: dialog.write(text))
    drink = question("Which drink?", "Drink", ["Tea", "Milk", "Water"])
    old = asks(drink)["request_id"]
    pending = asks(SNACK)
    assert pending["questions"][0]["free_text"] is True and pending["request_id"] != old
    assert asks(SNACK, "PermissionRequest")["request_id"] == pending["request_id"]  # the same prompt, told twice

    def approve(**body: Any) -> int:
        return client.post(f"/v1/sessions/{session}/approve", json=body, headers=auth).status_code

    assert approve(typed=["fig jam"]) == 400  # for which prompt?
    assert approve(typed=["fig jam"], expected=old) == 409
    assert approve(answers=[["Aple"]], expected=pending["request_id"]) == 400  # a label is never typed as words
    assert dialog.keys == []
    with caplog.at_level(logging.DEBUG):
        assert approve(typed=["fig jam"], expected=pending["request_id"]) == 200
    assert dialog.sent == [["fig jam"]] and "fig jam" not in caplog.text
    with app.state.pairing.db.connect() as conn:
        assert not conn.execute("SELECT COUNT(*) FROM audit_log WHERE detail LIKE '%fig jam%'").fetchone()[0]


def on_screen(screen: str, asked: PendingQuestion, text: str) -> list[str]:
    """What is sent to a real capture that stays as it is."""
    sent: list[str] = []
    with pytest.raises(Conflict):
        TerminalAnswers(CLAUDE, lambda: screen, lambda s: sent.extend(k.key or "" for k in s), sent.append,
                        sleep=lambda _: None, clock=iter(range(100)).__next__).run([asked], [[]], [text])  # fmt: skip
    return sent


def test_the_real_screens_read_as_drawn() -> None:
    wide = CLAUDE.parse_menu(screens.ASK_ONE_LONG_TYPED)
    assert wide and "".join(wide.options[wide.cursor].label.split()) == "".join(LONG.split())
    multi = CLAUDE.parse_menu(screens.ASK_ONE_MULTI_TYPED)
    assert multi and multi.options[multi.cursor].label == "[✔] plum jam" and multi.options[-1].label == "Submit"
    # A row that holds text, and a pane too short to show all it offers: nothing is typed.
    assert on_screen(screens.ASK_ONE_LONG_TYPED, SNACK, "fig") == []
    assert on_screen(screens.ASK_ONE_SHORT, SNACK, "fig") == []
    assert on_screen(screens.ASK_ONE_SHORT_ON_ROW, SNACK, "fig") == []


def test_a_question_still_on_screen_is_not_taken_for_gone() -> None:
    answers = TerminalAnswers(CLAUDE, lambda: "", lambda _: None, lambda _: None)
    on_submit, ticks = screens.ASK_ONE_MULTI_ON_SUBMIT, SNACK.model_copy(update={"multi_select": True})
    for worded in (True, False):
        assert not answers._typed_gone(ticks, "plum jam", on_submit, worded)
        assert not answers._typed_gone(SNACK, LONG, screens.ASK_ONE_LONG_TYPED, worded)
        assert not answers._ticked_gone(ticks, on_submit, worded)
        for unreadable in ("", "\n \n"):
            assert not answers._typed_gone(ticks, "plum jam", unreadable, worded)
            assert not answers._ticked_gone(ticks, unreadable, worded)
    assert answers._on_done("plum jam", on_submit) and not answers._on_done("plum", on_submit)
    assert not answers._on_done("plum jam", screens.ASK_ONE_MULTI_TYPED)  # the cursor is not there yet


@pytest.mark.parametrize("width", [40, 60, 100])
def test_a_multi_select_s_words_are_read_again_on_its_submit(width: int) -> None:
    text = "fresh pears cut into eight thin slices and then a cup of 2. something warm to drink"
    dialog = Dialog([SIZES], width)
    answer(dialog, [["Small"]], [text])
    assert dialog.sent == [["Small", text]]
    assert dialog.batches[-2:] == [["Down"], ["Enter"]]  # never sent as one


def test_a_submit_the_cursor_does_not_reach_gets_no_enter() -> None:
    stays = Dialog([SIZES])
    write = stays.write
    stays.write = lambda text: (write(text), stays.deaf.add("Down")) and None  # type: ignore[method-assign]
    assert "not sent" in refused(stays, ["medium"]) and "Enter" not in stays.keys
    changed = Dialog([SIZES])  # someone types on in the terminal as the cursor moves
    changed.on_done = lambda: changed.typed.__setitem__(0, "medium!")
    assert "not sent" in refused(changed, ["medium"]) and "Enter" not in changed.keys


def test_only_a_row_of_exactly_next_or_submit_goes_on() -> None:
    offered = question("Which parts?", "Part", ["Submit", "What comes Next"], multi=True)
    dialog = Dialog([offered])
    answer(dialog, [["What comes Next"]], ["Next"])  # its words are no such row either
    assert dialog.sent == [["What comes Next", "Next"]]
    none = Dialog([offered])
    none.done_label = "Go on to what comes Next"
    assert "not sent" in refused(none, ["fig"]) and "Enter" not in none.keys


def test_a_lone_multi_select_that_stays_is_said() -> None:
    dialog = Dialog([SIZES])
    dialog.stays = True
    assert "not offered for submitting" in refused(dialog, [None], [["Small"]]) and not dialog.done


def test_a_lone_multi_select_followed_by_another_prompt_is_answered() -> None:
    dialog = Dialog([SIZES])
    dialog.after = "● Next.\n" + screens.ASK_ONE_SHORT  # no input box in between
    answer(dialog, [["Small"]], [None])
    assert dialog.sent == [["Small"]]


NEXT = "And what comes after it?"


@pytest.mark.parametrize(("text", "following"), [
    ("No", ["No", "Yes"]), ("No", ["Not now", "Later"]), ("3", ["30 days", "60 days"]), ("Medium", ["Small", "Medium"]),
    ("S", ["Small", "Large"]), ("medium", ["Apple", "Banana", "Cherry", "medium"]),
])  # fmt: skip
@pytest.mark.parametrize("multi", [False, True])
def test_a_next_question_that_offers_the_typed_words_is_another_question(
    text: str, following: list[str], multi: bool
) -> None:
    for first in (SNACK, SNACK.model_copy(update={"multi_select": True})):
        dialog = Dialog([first, question(NEXT, "Next", following, multi)])
        answer(dialog, [[], [following[0]]], [text, None])
        assert dialog.done and dialog.sent == [[text], [following[0]]]


def test_a_next_question_with_the_same_options_and_the_typed_one_is_another_question() -> None:
    first, then = question("Tea?", "Tea", ["Yes", "No"]), question(NEXT, "Next", ["Yes", "No", "Maybe"])
    dialog = Dialog([first, then])
    answer(dialog, [[], ["Maybe"]], ["Maybe", None])
    assert dialog.done and dialog.sent == [["Maybe"], ["Maybe"]]


@pytest.mark.parametrize("last", [SNACK, SIZES])
def test_words_the_review_s_own_choices_start_with_are_sent(last: PendingQuestion) -> None:
    for text in ("Sub", "Submit answers", "C"):
        dialog = Dialog([SNACK.model_copy(update={"question": "First?"}), last])
        answer(dialog, [["Apple"], []], [None, text])
        assert dialog.done and dialog.sent == [["Apple"], [text]]


def test_a_lone_multi_select_followed_by_one_with_like_options_is_answered() -> None:
    dialog = Dialog([SIZES])
    dialog.after = screens.ASK_ONE_MULTI_TYPED.replace("Apple", "Small")
    answer(dialog, [["Small"]], ["medium"])
    assert dialog.sent == [["Small", "medium"]]


@pytest.mark.parametrize("questions", [[SNACK, SIZES], [SIZES, SNACK]])
def test_an_enter_not_taken_in_a_form_is_said_too(questions: list[PendingQuestion]) -> None:
    dialog = Dialog(questions)
    dialog.deaf = {"Enter"}
    assert "not sent" in refused(dialog, ["fig", None], [[], [questions[1].options[0].label]])
    assert dialog.keys.count("Enter") == 1


def test_a_prompt_that_comes_up_before_the_input_lock_is_not_answered(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    made = client.post("/v1/sessions", json={"runtime": "claude", "cwd": str(tmp_path)}, headers=auth)
    session = made.json()["id"]
    pane = next(iter(tmux.panes.values()))
    hook = {"Authorization": f"Bearer {pane.env['MUXTOWER_HOOK_TOKEN']}", "X-Muxtower-Session": session}
    drink = question("Which drink?", "Drink", ["Tea", "Milk", "Water"])
    shown = [Dialog([SNACK])]

    def asks(q: PendingQuestion) -> None:
        shown[0] = Dialog([q])
        told = {"question": q.question, "header": q.header, "options": [{"label": o.label} for o in q.options]}
        body = {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion", "tool_input": {"questions": [told]}}
        assert client.post("/v1/hooks/claude-code", json=body, headers=hook).status_code == 200

    monkeypatch.setattr(tmux, "capture", lambda *_, **__: shown[0].screen())
    monkeypatch.setattr(tmux, "send_key", lambda _, key: shown[0].key(Step(key=key)))
    monkeypatch.setattr(tmux, "send_text", lambda _, text: shown[0].write(text))
    directory = app.state.directory
    lock = directory._input_lock
    came: list[int] = []

    @contextmanager
    def after_another(session_id: str) -> Iterator[None]:
        came.append(1)
        asks(drink)  # the prompt the owner saw is answered in the terminal, and the next comes up
        with lock(session_id):
            yield

    for path, body in (
        ("approve", {"option": "1"}), ("approve", {"answers": [["Apple"]]}),
        ("approve", {"typed": ["fig"]}), ("deny", {}),
    ):  # fmt: skip
        monkeypatch.setattr(directory, "_input_lock", lock)
        asks(SNACK)
        seen = client.get(f"/v1/sessions/{session}", headers=auth).json()["pending"]["request_id"]
        monkeypatch.setattr(directory, "_input_lock", after_another)
        said = client.post(f"/v1/sessions/{session}/{path}", json={**body, "expected": seen}, headers=auth)
        assert said.status_code == 409 and shown[0].keys == [], (path, body, said.text)
    assert len(came) == 4
