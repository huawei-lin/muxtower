"""A message muxtower typed never wedges its receiver: left in the input box (its Enter lost, the paste drawn as
"[Pasted text #1 +5 lines]"), it is sent again, or said not sent, and never taken for the owner's draft, which would
hold back every task after it. The owner's own text there stays theirs."""

import math
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.spec import SubmitConfig
from muxtower.sessions.models import CreateSession
from muxtower.teams.ports import Task
from muxtower.terminal.given_up import PUSH_ROUNDS, PUSH_WAITS
from muxtower.terminal.models import SendInput
from muxtower.terminal.ports import PaneRef
from muxtower.terminal.typed import Look, Typed, flat
from tests import screens
from tests.fakes import FakePane, FakeTmux
from tests.test_submit import Clock, after, box, given_up, launch, send, unsent
from tests.test_teams import until

ENTER = ("key", "Enter")
REPORT = "The upload retries are in.\n\nTests:\n- a failed chunk\n- a chunk that gives up\nNothing else changed."  # 5
TOKEN = "[Pasted text #12 +5 lines]"  # noqa: S105 - how Claude Code draws it


@pytest.fixture(autouse=True)
def no_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("muxtower.terminal.service.PASTE_SECONDS", 0)


@pytest.fixture
def clock(app: FastAPI) -> Clock:
    return clocked(app)


def clocked(app: FastAPI) -> Clock:
    fake = Clock()
    app.state.terminal.submits.clock = fake
    app.state.terminal.submits.sleep = lambda _: None
    return fake


def agent(tmux: FakeTmux, pane: FakePane, monkeypatch: pytest.MonkeyPatch, draws: str, loses: int) -> list[str]:
    """An agent that draws what is pasted as `draws` and loses this many Enters. Returns the prompts it took."""
    took: list[str] = []
    held: list[str] = []
    left = [loses]
    paste, key = tmux.paste, tmux.send_key

    def pasted(ref: Any, text: str) -> None:
        paste(ref, text)
        held.append(text)
        pane.screen = box(draws)

    def pressed(ref: Any, name: str) -> None:
        key(ref, name)
        if name != "Enter" or not held:
            return
        if left[0]:
            left[0] -= 1
            return
        took.append("".join(held))
        held.clear()
        pane.screen = box("")

    monkeypatch.setattr(tmux, "paste", pasted)
    monkeypatch.setattr(tmux, "send_key", pressed)
    return took


def status(client: TestClient, auth: dict[str, str], sid: str) -> list[tuple[str, str | None]]:
    tasks = client.get(f"/v1/sessions/{sid}/tasks", headers=auth).json()
    return [(t["status"], t["held_reason"]) for t in tasks]


def test_a_collapsed_paste_whose_enter_was_lost_is_sent(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """The wedge: the box showed the token, not the text, which counted as "it left the box": said delivered."""
    sid, pane = launch(client, auth, tmux, tmp_path)
    took = agent(tmux, pane, monkeypatch, TOKEN, loses=2)
    send(client, auth, sid, REPORT)
    after(app, clock, 1.6)
    assert pane.sent == [("paste", REPORT), ENTER, ENTER] and took == []
    after(app, clock, 2.1)
    assert took == [REPORT]
    after(app, clock, 5.0)
    assert pane.sent == [("paste", REPORT), ENTER, ENTER, ENTER] and unsent(client, auth, sid) is None


def test_the_next_task_is_delivered_past_one_left_in_the_box(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    sid, pane = launch(client, auth, tmux, tmp_path)
    tasks = app.state.team_tasks
    took = agent(tmux, pane, monkeypatch, TOKEN, loses=4)
    tasks.send(None, "phone", sid, REPORT, wait=False)
    tasks.deliver()
    given_up(app, clock)
    assert took == [] and unsent(client, auth, sid) is not None  # never silently: the session says so
    tasks.send(None, "phone", sid, "And\nits docs.", wait=False)
    tasks.deliver()
    assert [t.partition("] ")[2] for t in took] == [REPORT, "And\nits docs."]
    assert status(client, auth, sid) == [("delivered", None)] * 2 and unsent(client, auth, sid) is None


def test_one_that_never_goes_holds_the_next_and_is_tried_again(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    sid, pane = launch(client, auth, tmux, tmp_path)
    took = agent(tmux, pane, monkeypatch, TOKEN, loses=6)
    send(client, auth, sid, REPORT)
    given_up(app, clock)
    tasks = app.state.team_tasks
    tasks.send(None, "phone", sid, "And\nits docs.", wait=False)
    tasks.deliver()  # three Enters more, all lost
    assert took == [] and status(client, auth, sid) == [("held", "input_box")]
    assert [kind for kind, _ in pane.sent].count("paste") == 1  # nothing typed after it
    tasks.deliver()  # the next round
    assert len(took) == 2 and status(client, auth, sid) == [("delivered", None)]


@pytest.mark.parametrize(
    "drawn",
    [
        "[Pasted text #13 +5 lines]",  # another paste of as many lines: the owner's
        "[Pasted text #12 +6 lines]",
        "[Pasted text #12]",
        TOKEN + " and one more thing",
        "half a draft",
    ],
)
def test_the_owners_text_is_never_sent(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock, drawn: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, REPORT)
    pane.screen = box(TOKEN)
    given_up(app, clock)
    assert unsent(client, auth, sid) is not None
    pane.screen = box(drawn)  # the owner changed the box: whatever is there now is theirs
    sent = pane.sent.copy()
    tasks = app.state.team_tasks
    for _ in range(2):  # before the capture loop saw it, and after
        tasks.send(None, "phone", sid, "And its docs.", wait=False)
        tasks.deliver()
        after(app, clock, 5.0)
    assert pane.sent == sent and unsent(client, auth, sid) is None
    assert status(client, auth, sid) == [("held", None), ("held", "input_box")]  # latest first


def test_a_draft_no_message_was_typed_into_is_the_owners(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, REPORT)
    pane.screen = box("")
    after(app, clock, 1.6)  # it went
    pane.screen = box(TOKEN)  # the owner calls it back from the history (Up), or pastes as much
    app.state.team_tasks.send(None, "phone", sid, "And its docs.", wait=False)
    app.state.team_tasks.deliver()
    given_up(app, clock)
    assert pane.sent == [("paste", REPORT), ENTER] and status(client, auth, sid) == [("held", "input_box")]


def test_text_typed_around_it_is_left_alone_and_said(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    submits = app.state.terminal.submits
    submits.verdicts = lambda: True
    for drawn in (f"wait {TOKEN}", "wait " + " ".join(REPORT.split())):
        pane.screen = box("")
        mark = submits.mark()
        app.state.terminal.send(sid, SendInput(text=REPORT, enter=True))
        sent = pane.sent.copy()
        pane.screen = box(drawn)
        after(app, clock, 1.6)
        assert submits.outcome(sid, mark, 0) is False and pane.sent == sent


def test_under_a_dialog_it_is_sent_once_the_box_shows_again(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, REPORT)
    pane.screen = screens.PERMISSION
    given_up(app, clock)
    assert pane.sent == [("paste", REPORT), ENTER]  # no key into the dialog
    pane.screen = box(TOKEN)
    after(app, clock, 1.0)
    assert pane.sent == [("paste", REPORT), ENTER, ENTER]


def test_another_prompts_hook_is_no_proof(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    head = {"Authorization": f"Bearer {pane.env['MUXTOWER_HOOK_TOKEN']}", "X-Muxtower-Session": sid}

    def hook(prompt: str) -> None:
        said = {"hook_event_name": "UserPromptSubmit", "prompt": prompt}
        assert client.post("/v1/hooks/claude-code", json=said, headers=head).is_success

    send(client, auth, sid, REPORT)
    pane.screen = box(TOKEN)
    hook("Something queued before it")
    after(app, clock, 1.6)
    assert pane.sent == [("paste", REPORT), ENTER, ENTER]
    hook(f'<pasted_content id="a1b2">\n{REPORT}\n</pasted_content>')
    given_up(app, clock)
    assert pane.sent == [("paste", REPORT), ENTER, ENTER]


def test_an_enter_tmux_failed_to_press_is_pressed_again(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    """Its words are in the box: a send that failed there would be typed again after them, or held for ever."""
    sid, pane = launch(client, auth, tmux, tmp_path)
    pane.screen = box("")

    def down(*_: Any) -> None:
        pane.screen = box(TOKEN)
        raise RuntimeError("tmux send-keys: no answer in 5 s")

    with monkeypatch.context() as broken:
        broken.setattr(tmux, "send_key", down)
        send(client, auth, sid, REPORT)
    after(app, clock, 1.6)
    assert pane.sent == [("paste", REPORT), ENTER]


@pytest.mark.parametrize("seen", [False, True], ids=["just-typed", "token-seen"])
def test_a_restart_still_knows_it_as_its_own(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, auth: dict[str, str], tmp_path: Path, seen: bool
) -> None:
    app = make_app()
    client = TestClient(app)
    clock = clocked(app)
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, REPORT)
    pane.screen = box(TOKEN)
    if seen:
        after(app, clock, 1.6)
    [row] = app.state.terminal.submits.store.load()
    assert (row.lines, row.token) == (5, TOKEN if seen else None) and "upload" not in repr(row)
    assert (tmp_path / "state" / "typed_input_key").stat().st_mode & 0o777 == 0o600  # what its digest is keyed with
    pane.sent.clear()

    app = make_app()
    client = TestClient(app)
    clock = clocked(app)
    app.state.terminal.submits._typed[sid].since = clock.now
    after(app, clock, 1.6)
    assert pane.sent == [ENTER]
    pane.screen = box("")
    after(app, clock, 2.1)
    assert app.state.terminal.submits.store.load() == []  # it went: nothing kept of it


def test_codex_collapses_by_characters(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, "codex")
    text = "check the build " * 80
    send(client, auth, sid, text)
    footer = "\n\n  ? for shortcuts\n"
    pane.screen = f"› [Pasted Content {len(text)} chars]{footer}"
    after(app, clock, 2.6)
    assert pane.sent[1:] == [ENTER, ENTER]
    pane.screen = f"› [Pasted Content {len(text) + 1} chars]{footer}"  # the owner's own
    after(app, clock, 2.6)
    assert pane.sent[1:] == [ENTER, ENTER]


def test_a_token_pattern_must_say_how_much() -> None:
    with pytest.raises(ValueError, match="lines or chars"):
        SubmitConfig(box="x", pasted=r"\[Pasted text #\d+\]")


# --- how each shipped runtime draws a paste -----------------------------------------------------------------------

# Seen with Claude Code 2.1.354 and Codex 0.177.3 (made-up words, pasted as muxtower pastes, Enter not pressed):
# Claude Code counts new lines, CRLF as two (tmux pastes each of its characters as a return), a trailing one too, and
# says none for one long line; Codex counts characters (code points). Both show a short paste as its words, CJK too.
LINE = "Check the build 检查构建 🛠️ 👩\u200d💻 again and report. "
SIX = [LINE] * 6
SHORT = [
    ("好的，请继续", "好的，请继续"),
    ("第一行\n第二行\n第三行", "第一行\n  第二行\n  第三行"),
    ("请检查一下这个构建" * 17, "请检查一下这个构建" * 13 + "\n  " + "请检查一下这个构建" * 4),
]
CLAUDE_BOX = "{rule}\n❯ {shown}\n{rule}\n  ⏵⏵ bypass permissions on\n"
CODEX_BOX = "› {shown}\n\n  ? for shortcuts\n"
# Seen with Antigravity CLI 1.6.2: a long line is counted in characters, many lines in lines (one more than its new
# lines, the outer ones cut off first).
AGY_BOX = "{rule}\n> {shown}\n{rule}\n                                        plan · a model\n"
ROWS = [f"line {i}" for i in range(30)]
SCREENS = {"claude-code": CLAUDE_BOX.replace("{rule}", "─" * 60), "codex": CODEX_BOX}
RENDERINGS = {
    "claude-code": (
        CLAUDE_BOX,
        [
            ("\n".join(SIX), "[Pasted text #1 +5 lines]"),
            ("\n".join(SIX) + "\n", "[Pasted text #2 +6 lines]"),
            ("\n".join(SIX) + "\n\n\n", "[Pasted text #3 +8 lines]"),
            ("\r\n".join(SIX), "[Pasted text #4 +10 lines]"),
            (LINE * 30, "[Pasted text #5]"),
            ("请检查 🛠️ 👩\u200d💻 然后回复", "请检查 🛠️  👩\u200d💻 然后回复"),
            *SHORT,
        ],
    ),
    "codex": (
        CODEX_BOX,
        [
            (LINE * 30, f"[Pasted Content {len(LINE * 30)} chars]"),
            ("\n".join([LINE * 4] * 60), f"[Pasted Content {len(LINE) * 240 + 59} chars]"),
            *SHORT,
        ],
    ),
    "antigravity": (
        AGY_BOX,
        [
            (LINE * 30, f"[Pasted text #1 {len(LINE * 30)} chars]"),
            ("\n".join([LINE * 4] * 60), "[Pasted text #2 +60 lines]"),
            ("\n".join(ROWS), "[Pasted text #3 +30 lines]"),
            ("\r\n".join(ROWS), "[Pasted text #4 +59 lines]"),
            *SHORT,
        ],
    ),
}


def test_every_shipped_runtime_recognises_a_paste_in_its_box(app: FastAPI) -> None:
    """A runtime that checks its box (`[submit]`) says here how it draws a paste; one that does not is typed into
    as before."""
    runtimes = app.state.sessions.runtimes
    shipped = {name: rt for name, rt in runtimes.items() if rt.from_shipped and rt.config.submit}
    assert set(shipped) == set(RENDERINGS)
    for name, runtime in shipped.items():
        screen, pastes = RENDERINGS[name]
        for text, shown in pastes:
            typed = message(text)
            box_text = runtime.typed_text(screen.format(rule="─" * 60, shown=shown))
            assert typed.look(runtime, box_text) is Look.HELD, (name, shown)
            assert typed.miscounted(runtime, box_text) is None
            assert typed.look(runtime, "") is Look.GONE and typed.look(runtime, None) is Look.NO_BOX
            other = message(text)
            assert other.look(runtime, "an owner's draft") is Look.UNKNOWN  # never seen there: not said gone
            assert typed.look(runtime, "an owner's draft") is Look.GONE  # it was there, and is not


def test_words_the_terminal_garbles_are_not_said_gone(app: FastAPI) -> None:
    """Codex in tmux draws a joined emoji as something else: not recognised, so it stays muxtower's own."""
    codex = app.state.sessions.runtimes["codex"]
    drawn = codex.typed_text(CODEX_BOX.format(shown="请检查 🛠️x    然后回复"))
    assert message("请检查 🛠️ 👩\u200d💻 然后回复").look(codex, drawn) is Look.UNKNOWN


def test_a_paste_seen_as_its_words_is_no_token_later(app: FastAPI) -> None:
    """A short message can be pasted too, and shows as it is: the owner's long paste of one line is not it."""
    claude = app.state.sessions.runtimes["claude-code"]
    typed = message("好的，请继续")
    assert typed.look(claude, "好的，请继续") is Look.HELD
    assert typed.look(claude, "[Pasted text #3]") is Look.GONE


def message(text: str) -> Typed:
    lines = text.count("\n") + text.count("\r")
    return Typed(PaneRef("s", "%1"), flat(text), 0, 0.0, b"k", lines=lines, chars=len(text))


def test_a_paste_drawn_as_nobody_declared_stays_its_own(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock,
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    sid, pane = launch(client, auth, tmux, tmp_path)
    submits = app.state.terminal.submits
    agent(tmux, pane, monkeypatch, "[Pasted text #1 +7 lines]", loses=9)
    send(client, auth, sid, REPORT)
    assert "counts a paste as 7, muxtower as 5" in caplog.text
    given_up(app, clock)
    assert pane.sent == [("paste", REPORT), ENTER]  # it cannot be told from the owner's: no key
    assert sid in submits._typed and submits._typed[sid].went is None  # and not said sent
    pane.screen = box("")
    after(app, clock, 1.0)
    assert sid not in submits._typed


# --- told not sent, then sent after all -----------------------------------------------------------------------------


def stuck_task(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock,
    sender: str | None = None,
) -> tuple[str, FakePane]:  # fmt: skip
    """A task typed, its Enters lost, said undeliverable."""
    sid, pane = launch(client, auth, tmux, tmp_path)
    tasks, submits = app.state.team_tasks, app.state.terminal.submits
    submits.verdicts = lambda: True
    tasks.send(sender, "phone", sid, REPORT, wait=False)
    thread = threading.Thread(target=tasks.deliver)
    thread.start()
    until(lambda: ENTER in pane.sent and sid in submits._typed and submits._typed[sid].since < math.inf)
    pane.screen = box(TOKEN)
    given_up(app, clock)
    thread.join(10)
    submits.verdicts = lambda: False
    assert status(client, auth, sid) == [("undeliverable", None)]
    return sid, pane


@pytest.mark.parametrize("how", ["push", "send", "hook"])
def test_a_task_told_undeliverable_and_sent_after_all_is_set_right(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock, how: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    tasks = app.state.team_tasks
    corrected: list[Any] = []
    tasks.corrected = corrected.append
    sid, pane = stuck_task(app, client, auth, tmux, tmp_path, clock)
    if how == "push":
        key = tmux.send_key

        def goes(ref: Any, name: str) -> None:
            key(ref, name)
            pane.screen = box("")

        monkeypatch.setattr(tmux, "send_key", goes)
        tasks.send(None, "phone", sid, "And its docs.", wait=False)
        tasks.deliver()
    elif how == "send":
        said = unsent(client, auth, sid)
        assert said is not None
        assert client.post(f"/v1/sessions/{sid}/unsent/{said['id']}/send", headers=auth).status_code == 204
        pane.screen = box("")
        after(app, clock, 9.0)
    else:  # sent from its terminal: the box is seen empty before the hook comes
        pane.screen = box("")
        after(app, clock, 1.0)
        assert unsent(client, auth, sid) is None and corrected == []
        app.state.terminal.submits.submitted(sid, f"[muxtower task from phone (a device, not a session)] {REPORT}")
    tasks.deliver()
    [task] = corrected
    assert task.status == "delivered" and task.delivered_at is not None
    assert status(client, auth, sid)[-1] == ("delivered", None)
    tasks.deliver()
    assert len(corrected) == 1  # said once


def test_one_cleared_from_the_box_is_not_said_delivered(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = stuck_task(app, client, auth, tmux, tmp_path, clock)
    pane.screen = box("")  # the owner cleared it: no hook
    for _ in range(4):
        after(app, clock, 3.0)
    app.state.team_tasks.deliver()
    assert status(client, auth, sid) == [("undeliverable", None)] and sid not in app.state.terminal.submits._typed


def test_its_sender_is_told_it_went_after_all(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    lead = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="lead"))
    tasks = app.state.team_tasks
    sid, _ = launch(client, auth, tmux, tmp_path)
    lead_pane = next(p for p in tmux.panes.values() if p.info.session_name == lead.tmux_session)
    lead_pane.screen = box("")
    task = Task(0, datetime.now(UTC), lead.id, "lead", sid, "Fix it.", "undeliverable", typed_id="m1")
    tasks.repo.add(task)
    tasks.repo.update(task)
    tasks.proved("m1")
    tasks.deliver()
    [told] = [text for kind, text in lead_pane.sent if kind in ("text", "paste")]
    assert told.endswith(f"Your task {task.id} to {sid}, said not delivered, was sent after all: do not send it again.")


# --- whose send may press it, and how often -------------------------------------------------------------------------


def test_the_owners_next_message_never_sends_it(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, REPORT)
    pane.screen = box(TOKEN)
    given_up(app, clock)
    sent = pane.sent.copy()
    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "Wait", "enter": True}, headers=auth)
    assert res.status_code == 409 and pane.sent == sent and unsent(client, auth, sid) is not None


def test_an_enter_that_only_adds_a_line_is_not_pressed_for_ever(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    submits, tasks = app.state.terminal.submits, app.state.team_tasks
    stuck: list[str] = []
    submits.stuck = stuck.append
    send(client, auth, sid, REPORT)
    pane.screen = box(TOKEN, "", "")
    given_up(app, clock)
    tasks.send(None, "phone", sid, "And its docs.", wait=False)
    for _ in range(PUSH_ROUNDS + 4):
        tasks.deliver()
    assert pane.sent.count(ENTER) == 3 + PUSH_ROUNDS * len(PUSH_WAITS)
    assert stuck == [sid] and status(client, auth, sid) == [("held", "input_box")]
    assert submits.store.load()[0].pushes == PUSH_ROUNDS  # not begun again by a restart


def test_a_send_waits_past_every_shipped_runtimes_verdict(app: FastAPI) -> None:
    submit = [r.config.submit for r in app.state.sessions.runtimes.values() if r.config.submit]
    assert len(submit) == 3
    assert app.state.team_tasks.answer_wait() >= max(s.verdict_after for s in submit) + sum(PUSH_WAITS)


# --- before its Enter -----------------------------------------------------------------------------------------------


def test_its_token_is_kept_before_its_enter(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    sid, pane = launch(client, auth, tmux, tmp_path)
    agent(tmux, pane, monkeypatch, TOKEN, loses=0)
    key, kept = tmux.send_key, []

    def pressed(ref: Any, name: str) -> None:
        kept.extend(app.state.terminal.submits.store.load())
        key(ref, name)

    monkeypatch.setattr(tmux, "send_key", pressed)
    send(client, auth, sid, REPORT)
    assert [row.token for row in kept] == [TOKEN]


def test_a_paste_that_failed_leaves_nothing_behind(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    sid, pane = launch(client, auth, tmux, tmp_path)
    submits = app.state.terminal.submits
    drawn = [""]

    def down(*_: Any) -> None:
        pane.screen = box(drawn[0])
        raise RuntimeError("tmux paste-buffer: no answer in 5 s")

    monkeypatch.setattr(tmux, "paste", down)
    with pytest.raises(RuntimeError):
        app.state.terminal.send(sid, SendInput(text=REPORT, enter=True))
    assert sid not in submits._typed and submits.store.load() == []
    drawn[0] = TOKEN  # it failed, yet went in: no failure to its sender
    app.state.terminal.send(sid, SendInput(text=REPORT, enter=True))
    after(app, clock, 1.6)
    assert pane.sent == [ENTER]


# --- what a restart must not forget ---------------------------------------------------------------------------------


def restarted(make_app: Callable[..., FastAPI]) -> tuple[FastAPI, TestClient, Clock]:
    app = make_app()
    clock = clocked(app)
    for typed in app.state.terminal.submits._typed.values():
        typed.since = clock.now
    return app, TestClient(app), clock


def rounds(app: FastAPI, clock: Clock) -> None:
    for _ in range(4):
        after(app, clock, 5.0)


ONE_LINE = "Check the build once more and report. " * 6 + "Thanks."


@pytest.mark.parametrize("seen", [True, False], ids=["seen-as-words", "never-seen"])
def test_after_a_restart_the_owners_paste_is_still_theirs(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, auth: dict[str, str], tmp_path: Path, seen: bool
) -> None:
    app, client, clock = restarted(make_app)
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, ONE_LINE)
    if seen:
        pane.screen = box(ONE_LINE)
        after(app, clock, 1.6)
    pane.sent.clear()
    app, client, clock = restarted(make_app)
    pane.screen = box("[Pasted text #7]")  # one long line, uncounted: the owner's
    rounds(app, clock)
    app.state.team_tasks.send(None, "phone", sid, "And its docs.", wait=False)
    app.state.team_tasks.deliver()
    assert pane.sent == [] and status(client, auth, sid) == [("held", "input_box")]


def test_one_left_to_the_owner_is_so_after_every_restart(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, auth: dict[str, str], tmp_path: Path
) -> None:
    app, client, clock = restarted(make_app)
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, REPORT)
    pane.screen = box(TOKEN)
    given_up(app, clock)
    said = unsent(client, auth, sid)
    pane.sent.clear()
    for _ in range(3):
        app, client, clock = restarted(make_app)
        rounds(app, clock)
        again = unsent(client, auth, sid)
        assert pane.sent == [] and said and again and again["at"] == said["at"]
    app.state.team_tasks.send(None, "phone", sid, "And its docs.", wait=False)
    for _ in range(PUSH_ROUNDS + 2):
        app.state.team_tasks.deliver()  # a task may still press it, within the rounds
    assert pane.sent == [ENTER] * PUSH_ROUNDS * len(PUSH_WAITS)
    pane.sent.clear()
    app, client, clock = restarted(make_app)
    rounds(app, clock)
    app.state.team_tasks.deliver()
    assert pane.sent == []


# --- a paste that failed and went in --------------------------------------------------------------------------------


def test_a_task_whose_paste_failed_yet_went_in_is_delivered_once(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    sid, pane = launch(client, auth, tmux, tmp_path)
    took = agent(tmux, pane, monkeypatch, TOKEN, loses=0)
    landed = tmux.paste

    def fails(ref: Any, text: str) -> None:
        landed(ref, text)
        raise RuntimeError("tmux paste-buffer: no answer in 5 s")

    tasks = app.state.team_tasks
    tasks.send(None, "phone", sid, REPORT, wait=False)
    with monkeypatch.context() as broken:
        broken.setattr(tmux, "paste", fails)
        tasks.deliver()
    after(app, clock, 1.6)
    for _ in range(3):
        tasks.deliver()
        after(app, clock, 2.0)
    assert len(took) == 1 and status(client, auth, sid) == [("delivered", None)]


# --- what is proof, and who is told ---------------------------------------------------------------------------------


def test_a_hook_with_no_prompt_proves_nothing_once_given_up(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = stuck_task(app, client, auth, tmux, tmp_path, clock)
    submits = app.state.terminal.submits
    submits.submitted(sid)
    assert unsent(client, auth, sid) is not None
    pane.screen = box("")
    after(app, clock, 1.0)
    submits.submitted(sid)
    app.state.team_tasks.deliver()
    assert status(client, auth, sid) == [("undeliverable", None)]


def test_its_hook_is_waited_for_while_the_agent_works(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = stuck_task(app, client, auth, tmux, tmp_path, clock)
    head = {"Authorization": f"Bearer {pane.env['MUXTOWER_HOOK_TOKEN']}", "X-Muxtower-Session": sid}
    working = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "make"}}
    assert client.post("/v1/hooks/claude-code", json=working, headers=head).is_success
    assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["state"] == "busy"
    pane.screen = box("", footer="  esc to interrupt")  # into its queue
    for _ in range(4):
        after(app, clock, 4.0)
    app.state.terminal.submits.submitted(sid, f"[muxtower task from phone (a device, not a session)] {REPORT}")
    app.state.team_tasks.deliver()
    assert status(client, auth, sid) == [("delivered", None)]


def test_the_owner_is_told_once_of_one_that_cannot_be_told(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, "codex")
    stuck: list[str] = []
    app.state.terminal.submits.stuck = stuck.append
    send(client, auth, sid, "请检查 👩\u200d💻 然后回复")
    pane.screen = CODEX_BOX.format(shown="请检查 x    然后回复")
    after(app, clock, 2.6)
    sent = pane.sent.copy()
    app.state.team_tasks.send(None, "phone", sid, "And its docs.", wait=False)
    for _ in range(3):
        app.state.team_tasks.deliver()
    assert stuck == [sid] and pane.sent == sent and status(client, auth, sid) == [("held", "input_box")]


# --- short messages that are pasted for what they hold --------------------------------------------------------------

PASTED_SHORT = [
    pytest.param("好的，请继续", "好的，请继续", id="cjk"),
    pytest.param("run\x07 the\x1b[31m tests\tnow\x9b", "run the[31m tests\tnow", id="control-characters"),
    pytest.param("先看 \x1b[201~再改 \x1b[20\x1b[201~1~end", "先看 再改 [201~end", id="paste-end"),
]


@pytest.mark.parametrize("runtime", ["claude-code", "codex"])
@pytest.mark.parametrize("text, goes", PASTED_SHORT)
def test_a_short_paste_whose_enter_was_lost_is_sent(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock,
    monkeypatch: pytest.MonkeyPatch, runtime: str, text: str, goes: str,
) -> None:  # fmt: skip
    """What is looked for in the box is what the agent got: the text without markers and control characters."""
    monkeypatch.setattr("tests.test_delivery_wedge.box", lambda shown: SCREENS[runtime].format(shown=shown))
    sid, pane = launch(client, auth, tmux, tmp_path, runtime)
    pane.screen = SCREENS[runtime].format(shown="")
    took = agent(tmux, pane, monkeypatch, goes.expandtabs(4), loses=1)
    send(client, auth, sid, text)
    [row] = app.state.terminal.submits.store.load()
    assert (row.lines, row.chars, row.known, row.token) == (0, len(goes), True, None)
    after(app, clock, 2.6)
    assert pane.sent == [("paste", goes), ENTER, ENTER] and took == [goes]
    after(app, clock, 5.0)
    assert pane.sent == [("paste", goes), ENTER, ENTER] and unsent(client, auth, sid) is None


@pytest.mark.parametrize("drawn", ["[Pasted text #7]", "好的，请继续 half a draft", "half a draft"])
@pytest.mark.parametrize("text, goes", PASTED_SHORT)
def test_the_owners_text_is_not_taken_for_a_short_paste(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock,
    text: str, goes: str, drawn: str,
) -> None:  # fmt: skip
    """Never seen in the box (it drew late, then went): one long line the owner pasted counts nothing either."""
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, text)
    pane.screen = box(drawn)
    given_up(app, clock)
    app.state.team_tasks.send(None, "phone", sid, "And its docs.", wait=False)
    app.state.team_tasks.deliver()
    assert pane.sent == [("paste", goes), ENTER] and status(client, auth, sid) == [("held", "input_box")]


def test_new_lines_an_agent_would_not_count_are_cut_before_the_paste(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, clock: Clock,
) -> None:  # fmt: skip
    """An agent whose token counts all lines drops the outer new lines first: kept, the counts would differ and the
    message never be recognised."""
    sid, pane = launch(client, auth, tmux, tmp_path, "antigravity")
    pane.screen = AGY_BOX.format(rule="─" * 60, shown="")
    send(client, auth, sid, "\n\n" + "\n".join(ROWS) + "\r\n\n")
    assert ("paste", "\n".join(ROWS)) in pane.sent
