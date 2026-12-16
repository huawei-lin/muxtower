"""Sending composer text while an agent asks a multiple-choice question skips/dismisses the question
and sends the user's message instead, rather than trapping it in held_inputs or typing into the menu."""

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from muxtower.runtimes.models import AgentState, Option, PendingQuestion, QuestionOption
from muxtower.runtimes.spec import RuleConfig, Runtime, RuntimeConfig
from muxtower.sessions.live import HookState
from muxtower.sessions.models import Capabilities, PendingAction, Session, SessionSource, StateSource
from muxtower.terminal.models import ImageInput
from muxtower.terminal.ports import PaneRef
from tests import screens
from tests.fakes import FakePane, FakeTmux

CODEX_EMPTY_IDLE = "› \n\n  gpt-5.5 default · ~/projects/web\n"
ANTIGRAVITY_QUESTION = "\n".join(
    [
        "Question",
        "──────────────────────────────────────",
        "",
        "Question 1/1: Pick an option",
        "> 1. Option A",
        "  2. Option B",
        "",
        "  ↑/↓ Navigate · enter Submit · esc Skip",
        "esc to cancel",
    ]
)
ANTIGRAVITY_IDLE = "\n".join(
    [
        "──────────────────────────────────────",
        "> ",
        "──────────────────────────────────────",
        "  ? for shortcuts",
    ]
)
ANTIGRAVITY_BUSY = "\n".join(
    [
        "⡿  Generating...",
        "──────────────────────────────────────",
        "> ",
        "──────────────────────────────────────",
        "esc to cancel",
    ]
)
ANTIGRAVITY_MODEL_MENU = "\n".join(
    [
        "Select model",
        "──────────────────────────────────────",
        "> 1. Gemini 4 Neon",
        "  2. Gemini 3 Pro",
        "",
        "  ↑/↓ Navigate · enter Select · esc Cancel",
    ]
)


def _dismiss_on_escape(tmux: FakeTmux, pane: FakePane, after_screen: str) -> None:
    """Wrap `tmux.send_key` so pressing Escape closes the question dialog and shows `after_screen`."""
    orig = tmux.send_key

    def send_key(ref: PaneRef, key: str) -> None:
        orig(ref, key)
        if ref.pane_id == pane.info.pane_id and key == "Escape":
            pane.screen = after_screen

    tmux.send_key = send_key  # type: ignore[method-assign]


def _fast_dismiss(app: FastAPI) -> None:
    app.state.directory._sleep = lambda _: None
    app.state.directory._dismiss_poll = 0.01
    app.state.directory._dismiss_wait = 0.05


def test_rule_config_dismiss_on_input_validation() -> None:
    with pytest.raises(ValidationError, match="dialog state"):
        RuleConfig(name="bad", state=AgentState.IDLE, pattern="x", dismiss_on_input=True)
    with pytest.raises(ValidationError, match="text and login"):
        RuleConfig(name="bad", state=AgentState.NEEDS_ANSWER, pattern="x", login=True, dismiss_on_input=True)
    with pytest.raises(ValidationError, match="text and login"):
        RuleConfig(name="bad", state=AgentState.NEEDS_ANSWER, pattern="x", takes_text=True, dismiss_on_input=True)

    rt = Runtime(
        RuntimeConfig(
            name="example",
            binary="example",
            hold_dialog_input=False,
            rules=[RuleConfig(name="q", state=AgentState.NEEDS_ANSWER, pattern="Question", dismiss_on_input=True)],
        ),
        "test",
    )
    assert "q" in rt.deliver_after
    classified = rt.classify("Question")
    assert classified.dismiss_on_input and classified.deliver_after


@pytest.mark.parametrize(
    ("command", "question_screen", "idle_screen"),
    [
        ("claude", screens.QUESTION, screens.IDLE),
        (
            "claude",
            "←  ☐ DB  ✔ Submit  →\nWhich database?\n❯ 1. SQLite\n  2. Postgres\n",
            screens.IDLE,
        ),
        ("codex", screens.CODEX_QUESTION, CODEX_EMPTY_IDLE),
        ("agy", ANTIGRAVITY_QUESTION, ANTIGRAVITY_IDLE),
        ("agy", ANTIGRAVITY_QUESTION, ANTIGRAVITY_BUSY),
    ],
)
def test_sending_text_during_question_dismisses_and_delivers(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    command: str,
    question_screen: str,
    idle_screen: str,
) -> None:
    _fast_dismiss(app)
    pane = tmux.add_pane("default", "work", command)
    pane.screen = question_screen
    app.state.monitor.tick()
    sid = client.get("/v1/sessions", headers=auth).json()[0]["id"]

    # Simulate a hook that also reported a question (must be cleared once Escape closes the dialog).
    live = app.state.sessions.live_of(sid)
    live.hook = HookState(
        state=AgentState.NEEDS_ANSWER,
        at=0.0,
        tool_name="AskUserQuestion",
        questions=[PendingQuestion(question="Which?", options=[QuestionOption(label="A"), QuestionOption(label="B")])],
    )
    _dismiss_on_escape(tmux, pane, idle_screen)

    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "Use DuckDB instead", "enter": True}, headers=auth)
    assert res.status_code == 204, res.text
    assert pane.sent == [("key", "Escape"), ("text", "Use DuckDB instead"), ("key", "Enter")]
    shown = client.get(f"/v1/sessions/{sid}", headers=auth).json()
    assert shown["held_inputs"] == []
    assert live.hook is None


def test_wrapped_question_with_hook_questions_dismisses_on_input(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    _fast_dismiss(app)
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = "────────────────────\nWhich database?\n❯ 1. SQLite\n  2. Postgres\nEsc to cancel\n"
    app.state.monitor.tick()
    sid = client.get("/v1/sessions", headers=auth).json()[0]["id"]
    live = app.state.sessions.live_of(sid)
    live.hook = HookState(
        state=AgentState.NEEDS_ANSWER,
        at=0.0,
        tool_name="AskUserQuestion",
        questions=[PendingQuestion(question="Which?", options=[QuestionOption(label="SQLite")])],
    )
    app.state.monitor.tick()
    _dismiss_on_escape(tmux, pane, screens.IDLE)

    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "Neither", "enter": True}, headers=auth)
    assert res.status_code == 204, res.text
    assert pane.sent == [("key", "Escape"), ("text", "Neither"), ("key", "Enter")]
    assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["held_inputs"] == []


@pytest.mark.parametrize(
    ("command", "question_screen", "idle_screen"),
    [
        ("claude", screens.QUESTION, screens.IDLE),
        ("codex", screens.CODEX_QUESTION, CODEX_EMPTY_IDLE),
        ("agy", ANTIGRAVITY_QUESTION, ANTIGRAVITY_IDLE),
    ],
)
def test_slow_question_dismiss_falls_back_to_auto_held_delivery(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    command: str,
    question_screen: str,
    idle_screen: str,
) -> None:
    _fast_dismiss(app)
    pane = tmux.add_pane("default", "work", command)
    pane.screen = question_screen
    app.state.monitor.tick()
    sid = client.get("/v1/sessions", headers=auth).json()[0]["id"]

    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "Use DuckDB", "enter": True}, headers=auth)
    assert res.status_code == 202, res.text
    assert pane.sent == [("key", "Escape")]
    held = client.get(f"/v1/sessions/{sid}", headers=auth).json()["held_inputs"]
    assert len(held) == 1 and held[0]["delivery"] == "auto"

    pane.screen = idle_screen
    app.state.monitor.tick()
    assert pane.sent == [("key", "Escape"), ("text", "Use DuckDB"), ("key", "Enter")]
    assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["held_inputs"] == []


@pytest.mark.parametrize(
    ("command", "dialog_screen"),
    [
        ("claude", screens.PERMISSION),
        ("claude", screens.LOGIN_SELECT),
        ("agy", ANTIGRAVITY_MODEL_MENU),
    ],
)
def test_non_question_dialogs_are_not_dismissed_on_input(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, command: str, dialog_screen: str
) -> None:
    _fast_dismiss(app)
    pane = tmux.add_pane("default", "work", command)
    pane.screen = dialog_screen
    app.state.monitor.tick()
    sid = client.get("/v1/sessions", headers=auth).json()[0]["id"]

    res = client.post(f"/v1/sessions/{sid}/input", json={"text": "wait for me", "enter": True}, headers=auth)
    assert res.status_code == 202, res.text
    assert pane.sent == []


class FakeQuestionSource:
    """Minimal SessionSourcePort stub exercising non-pane sources (headless Codex, Remote Control)."""

    def __init__(self, session_id: str, state: AgentState, pending: PendingAction) -> None:
        self.session_id = session_id
        self.state = state
        self.pending: PendingAction | None = pending
        self.calls: list[tuple[str, Any]] = []

    def owns(self, session_id: str) -> bool:
        return session_id == self.session_id

    def views(self) -> list[Session]:
        return [self.get(self.session_id)]

    def get(self, session_id: str) -> Session:
        now = datetime.now(UTC)
        return Session(
            id=session_id,
            name="Remote",
            runtime="codex",
            cwd="/work",
            source=SessionSource.CODEX,
            capabilities=Capabilities(
                screen=False, conversation=True, keys=["Escape"], resize=False, terminate=False, rename=False
            ),
            state=self.state,
            state_source=StateSource.HOOK,
            matched_rule=None,
            needs_attention=self.pending is not None,
            pending=self.pending,
            last_message=None,
            auto_approve=False,
            can_auto_approve=False,
            created_at=now,
            updated_at=now,
        )

    def deny(self, session_id: str) -> AgentState:
        self.calls.append(("deny", session_id))
        prev = self.state
        self.state = AgentState.BUSY
        self.pending = None
        return prev

    def send_text(self, session_id: str, text: str, images: list[ImageInput] | None = None) -> None:
        self.calls.append(("send_text", text))


def test_non_pane_source_question_dismissed_on_input_but_permission_is_not(
    make_app: Callable[..., FastAPI], tmp_path: Path
) -> None:
    q_source = FakeQuestionSource(
        "src-q",
        AgentState.NEEDS_ANSWER,
        PendingAction(
            state=AgentState.NEEDS_ANSWER,
            tool_name="request_user_input",
            detail="Pick one",
            options=[Option(key="1", label="A"), Option(key="2", label="B")],
        ),
    )
    p_source = FakeQuestionSource(
        "src-p",
        AgentState.NEEDS_PERMISSION,
        PendingAction(
            state=AgentState.NEEDS_PERMISSION,
            tool_name="exec_command",
            detail="rm -rf tmp",
            options=[Option(key="accept", label="Yes")],
        ),
    )
    app = make_app(config_dir=tmp_path / "cfg")
    app.state.directory.sources.extend([q_source, p_source])
    client = TestClient(app)
    _, token = app.state.tokens.create("phone")
    headers = {"Authorization": f"Bearer {token}"}

    res_q = client.post("/v1/sessions/src-q/input", json={"text": "Do C instead", "enter": True}, headers=headers)
    assert res_q.status_code == 204
    assert q_source.calls == [("deny", "src-q"), ("send_text", "Do C instead")]

    res_p = client.post("/v1/sessions/src-p/input", json={"text": "Hold on", "enter": True}, headers=headers)
    assert res_p.status_code == 204
    assert p_source.calls == [("send_text", "Hold on")]
