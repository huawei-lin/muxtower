"""A multiple-choice prompt answered all at once: checked against what it offers, then, in a terminal, as
keys one question at a time against Claude Code's screens (drawn here as it draws them)."""

import pytest

from muxtower.approval.answers import TerminalAnswers, check_answers
from muxtower.errors import Conflict, Invalid
from muxtower.runtimes.models import PendingQuestion, QuestionOption
from muxtower.runtimes.spec import Step, load_runtimes


def question(text: str, labels: list[str], multi: bool = False) -> PendingQuestion:
    options = [QuestionOption(label=label, description=label) for label in labels]
    return PendingQuestion(question=text, header=text.split()[1], multi_select=multi, options=options)


FRUIT = question("Which fruits do you like?", ["Apple", "Banana", "Cherry"], multi=True)
SIZE = question("Which size?", ["Small", "Large"])
RULE = "─" * 100


class ClaudeCodeDialog:
    """AskUserQuestion as Claude Code draws it: a tab per question, a review, and a cursor moved by keys."""

    def __init__(self, questions: list[PendingQuestion]) -> None:
        self.questions = questions
        self.tab, self.cursor = 0, 0
        self.ticked: list[set[str]] = [set() for _ in questions]
        self.picked: list[list[str]] = [[] for _ in questions]
        self.submitted = False

    def _rows(self) -> int:  # what the cursor can be on
        if self.tab == len(self.questions):
            return 2
        q = self.questions[self.tab]
        return len(q.options) + (2 if q.multi_select else 1)  # + Type something (+ Next)

    def key(self, step: Step) -> None:
        if step.key == "Down":
            self.cursor = min(self.cursor + 1, self._rows() - 1)
        elif step.key == "Up":
            self.cursor = max(self.cursor - 1, 0)
        elif step.key == "Enter":
            self._enter()

    def _enter(self) -> None:
        if self.tab == len(self.questions):
            self.submitted = self.cursor == 0
            return
        q = self.questions[self.tab]
        if self.cursor < len(q.options):
            label = q.options[self.cursor].label
            if q.multi_select:
                self.ticked[self.tab] ^= {label}
                return
            self.picked[self.tab] = [label]
        elif q.multi_select and self.cursor == len(q.options) + 1:  # Next
            self.picked[self.tab] = [o.label for o in q.options if o.label in self.ticked[self.tab]]
        else:
            return
        self.tab, self.cursor = self.tab + 1, 0
        if self.tab == len(self.questions) == 1 and not q.multi_select:  # a single choice needs no review
            self.submitted = True

    def screen(self) -> str:
        if self.submitted:
            return f"● The question was answered.\n{RULE}\n❯ \n{RULE}"
        lines = [RULE]
        if len(self.questions) > 1:
            lines.append("←  " + "  ".join(f"☐ {q.header}" for q in self.questions) + "  ✔ Submit  →")
        if self.tab == len(self.questions):
            lines += ["Review your answers", "Ready to submit your answers?"]
            lines += [
                f"{'❯' if self.cursor == i else ' '} {i + 1}. {t}" for i, t in enumerate(["Submit answers", "Cancel"])
            ]
            return "\n".join(lines)
        q = self.questions[self.tab]
        lines.append(q.question)
        for i, o in enumerate(q.options):
            box = ("[✔] " if o.label in self.ticked[self.tab] else "[ ] ") if q.multi_select else ""
            lines += [f"{'❯' if self.cursor == i else ' '} {i + 1}. {box}{o.label}", f"       {o.description}"]
        n = len(q.options)
        lines.append(f"{'❯' if self.cursor == n else ' '} {n + 1}. {'[ ] ' if q.multi_select else ''}Type something")
        if q.multi_select:
            lines.append(f"{'❯' if self.cursor == n + 1 else ' '}    {'Next' if len(self.questions) > 1 else 'Submit'}")
        lines += [RULE, f"  {n + 2}. Chat about this", "Enter to select · Tab/Arrow keys to navigate · Esc to cancel"]
        return "\n".join(lines)


def answer(dialog: ClaudeCodeDialog, answers: list[list[str]]) -> None:
    def send(steps: list[Step]) -> None:
        for step in steps:
            dialog.key(step)

    TerminalAnswers(load_runtimes(None)["claude-code"], dialog.screen, send, sleep=lambda _: None).run(
        dialog.questions, answers
    )


def test_several_questions_are_ticked_picked_and_submitted() -> None:
    dialog = ClaudeCodeDialog([FRUIT, SIZE])
    answer(dialog, [["Cherry", "Apple"], ["Large"]])
    assert dialog.submitted and dialog.picked == [["Apple", "Cherry"], ["Large"]]


def test_a_single_question_is_done_once_answered() -> None:
    dialog = ClaudeCodeDialog([SIZE])
    answer(dialog, [["Large"]])
    assert dialog.submitted and dialog.picked == [["Large"]]
    dialog = ClaudeCodeDialog([FRUIT])  # its options end in Submit, not Next
    answer(dialog, [["Banana"]])
    assert dialog.submitted and dialog.picked == [["Banana"]]


def test_a_dialog_that_does_not_follow_is_left_to_the_terminal() -> None:
    dialog = ClaudeCodeDialog([FRUIT, SIZE])
    dialog.screen = lambda: "something else entirely"  # type: ignore[method-assign]
    with pytest.raises(Conflict, match="question 1"):
        TerminalAnswers(load_runtimes(None)["claude-code"], dialog.screen, lambda _: None, sleep=lambda _: None,
                        clock=iter(range(100)).__next__).run([FRUIT, SIZE], [["Apple"], ["Small"]])  # fmt: skip


def test_answers_are_checked_against_the_questions() -> None:
    assert check_answers([FRUIT, SIZE], [["Apple", "Apple"], ["Small"]]) == [["Apple"], ["Small"]]
    with pytest.raises(Invalid, match="each of the 2"):
        check_answers([FRUIT, SIZE], [["Apple"]])
    with pytest.raises(Invalid, match="takes one answer"):
        check_answers([SIZE], [["Small", "Large"]])
    with pytest.raises(Invalid, match="offers no 'Kiwi'"):
        check_answers([FRUIT], [["Kiwi"]])
    with pytest.raises(Conflict):
        check_answers([], [["Apple"]])


class PreviewDialog(ClaudeCodeDialog):
    """A question whose options carry mockups: the focused one's preview in a frame beside the list, and a
    Notes line under it (as Claude Code draws them)."""

    def screen(self) -> str:
        if self.submitted:
            return super().screen()
        q = self.questions[0]
        left = [f"{'❯' if self.cursor == i else ' '} {i + 1}. {o.label}" for i, o in enumerate(q.options)]
        n = len(q.options)
        left.append(f"{'❯' if self.cursor == n else ' '} {n + 1}. Type something.")
        preview = (q.options[self.cursor].preview or "") if self.cursor < n else ""
        body = preview.splitlines()
        width = max((len(b) for b in body), default=0) + 2
        frame = ["┌" + "─" * width + "┐", *(f"│ {b.ljust(width - 1)}│" for b in body), "└" + "─" * width + "┘"]
        rows = [f"{(left[i] if i < len(left) else '').ljust(36)}{frame[i] if i < len(frame) else ''}".rstrip()
                for i in range(max(len(left), len(frame)))]  # fmt: skip
        return "\n".join([RULE, q.question, "", *rows, "", "     Notes: press n to add notes", RULE,
                          "Enter to select · ↑/↓ to navigate · n to add notes · Esc to cancel"])  # fmt: skip


def test_a_question_with_previews_is_answered_by_its_label() -> None:
    shot = "┌────────────┐\n│ ▍● planner │\n│ ○ 天气 19h  │\n└────────────┘"
    options = [
        QuestionOption(label="Accent bar + tint (Recommended)", preview=shot),
        QuestionOption(label="Solid accent row", preview=shot),
        QuestionOption(label="Outline card", preview=shot),
    ]
    dialog = PreviewDialog([PendingQuestion(question="How should it stand out?", header="Highlight", options=options)])
    answer(dialog, [["Outline card"]])
    assert dialog.submitted and dialog.picked == [["Outline card"]]


class AutoSubmitDialog:
    """A multi-question TUI (like Codex / Antigravity) whose long CJK options soft-wrap to column 0 and
    whose final question submits immediately without a separate "Submit answers" review screen."""

    def __init__(self, questions: list[PendingQuestion]) -> None:
        self.questions = questions
        self.tab, self.cursor = 0, 0
        self.picked: list[list[str]] = [[] for _ in questions]
        self.submitted = False

    def key(self, step: Step) -> None:
        if step.key == "Down":
            self.cursor = min(self.cursor + 1, len(self.questions[self.tab].options))
        elif step.key == "Up":
            self.cursor = max(self.cursor - 1, 0)
        elif step.key == "Enter":
            q = self.questions[self.tab]
            if self.cursor < len(q.options):
                self.picked[self.tab] = [q.options[self.cursor].label]
                self.tab, self.cursor = self.tab + 1, 0
                if self.tab == len(self.questions):
                    self.submitted = True

    def screen(self) -> str:
        if self.submitted:
            return "• Working (1s • esc to interrupt)\n\n› Ask Codex to do anything\n"
        q = self.questions[self.tab]
        lines = [RULE, f"Question {self.tab + 1}/{len(self.questions)}: {q.question}", ""]
        for i, o in enumerate(q.options):
            prefix = f"{'›' if self.cursor == i else ' '} {i + 1}. "
            # Simulate a CJK option wrapping to column 0 mid-sentence.
            if len(o.label) > 30:
                lines.append(prefix + o.label[:30])
                lines.append(o.label[30:])
            else:
                lines.append(prefix + o.label)
        lines.append(f"  {len(q.options) + 1}. Write-in...")
        lines.append("")
        lines.append("  enter to submit answer")
        return "\n".join(lines)


def test_wrapped_cjk_multi_question_dialog_answers_and_auto_submits() -> None:
    q1 = PendingQuestion(
        question="Side chat 的底层回答方式希望采用哪种？",
        options=[
            QuestionOption(
                label="(Recommended) 独立轻量 AI 对话：后端通过已登录的 Agent CLI"
                "（如 claude/codex 等，参考 summaries 模式，不打断也不污染主 session）"
            ),
            QuestionOption(label="直接给当前 session 的 Agent 发旁路提问"),
        ],
    )
    q2 = PendingQuestion(
        question="上下文能力与记录保留策略？",
        options=[
            QuestionOption(
                label="(Recommended) 自动带入当前 session 近期对话作为背景上下文"
                "（纯文本问答、不执行工具），按 session 保留历史记录并可清空/新开"
            ),
            QuestionOption(label="仅发送选中文本与你的问题"),
        ],
    )
    dialog = AutoSubmitDialog([q1, q2])

    def send(steps: list[Step]) -> None:
        for step in steps:
            dialog.key(step)

    TerminalAnswers(load_runtimes(None)["codex"], dialog.screen, send, sleep=lambda _: None).run(
        [q1, q2],
        [[q1.options[0].label], [q2.options[1].label]],
    )
    assert dialog.submitted
    assert dialog.picked == [[q1.options[0].label], [q2.options[1].label]]
