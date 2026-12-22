"""A message muxtower typed never wedges its receiver: left in the input box (its Enter lost, the paste drawn as
"[Pasted text #1 +5 lines]"), it is sent again, or said not sent, and never taken for the owner's draft, which would
hold back every task after it. The owner's own text there stays theirs."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.spec import SubmitConfig
from muxtower.terminal.models import SendInput
from tests import screens
from tests.fakes import FakePane, FakeTmux
from tests.test_submit import Clock, after, box, given_up, launch, send, unsent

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
