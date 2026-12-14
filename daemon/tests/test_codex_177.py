"""Codex 0.177.3's screens, as the PM saw them live (the first-start sign-in, the composer, the working line,
the end of a turn, the footer) and, for its question, the words in its binary: each still reads as before,
and none of its footers reads as a dialog. The logos are made up; the sign-in's animates above it."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import screens
from tests.fakes import FakeTmux

LOGOS = [
    "",
    "   .-''-.\n  /  >_  \\\n  \\ ~~~~ /\n   '-..-'",
    "  ░░▒▒▓▓██\n  ██▓▓▒▒░░  1. 2. 3.\n  > Press enter to continue <",  # an animation frame with stray glyphs
]


def sign_in(logo: str, on: int = 1) -> str:
    choices = [
        ("Sign in with ChatGPT", "Usage included with Plus, Pro, Business, and Enterprise plans"),
        ("Sign in with Device Code", "Sign in from another device with a one-time code"),
        ("Sign in another way", "Use an API key or another provider"),
    ]
    lines = [
        logo,
        "",
        "  Welcome to Codex, OpenAI's command-line coding agent",
        "",
        "  Choose how you want to use Codex.",
        "",
    ]
    for n, (label, note) in enumerate(choices, 1):
        lines += [f"{'>' if n == on else ' '} {n}. {label}", f"     {note}", ""]
    lines.append("  Press enter to continue")
    return "\n".join(lines) + "\n"


BOX = "› Ask Codex to do anything\n\n  ← for agents · ? for shortcuts\n"
IDLE = "• Done.\n\n" + BOX
WARNED = "• Done.\n\n› Ask Codex to do anything\n\n  ⚠ 1 warning · f2 to view · ← for agents · ? for shortcuts\n"
BUSY = "› Plan the launch\n\n◦ Working (2s • esc to interrupt)\n\n" + BOX
WORKED = "• Done.\n\n─ Worked for 5s • 5:21 PM ─\n\n" + BOX


@pytest.mark.parametrize("logo", LOGOS)
@pytest.mark.parametrize("on", [1, 2])
def test_the_first_start_sign_in_is_read_with_its_ascii_cursor_whatever_the_logo(logo: str, on: int) -> None:
    rt = load_runtimes(None)["codex"]
    found = rt.classify(sign_in(logo, on))
    assert (found.state, found.rule) == (AgentState.NEEDS_ANSWER, "first-start-sign-in")
    assert found.menu is not None
    assert [o.key for o in found.menu.options] == ["1", "2", "3"]
    assert found.menu.options[1].label.startswith("Sign in with Device Code")
    assert rt.choose_option(found.state, found.menu.options) is None  # how to sign in is the owner's choice
    assert rt.classify(sign_in(logo, on).replace("Press enter", "PRESS ENTER")).rule == "first-start-sign-in"


def test_signing_in_from_the_phone_moves_from_the_ascii_cursor(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    pane = tmux.add_pane("default", "work", "codex")
    pane.screen = sign_in(LOGOS[1])
    app.state.monitor.tick()
    sid = client.get("/v1/sessions", headers=auth).json()[0]["id"]
    assert client.post(f"/v1/sessions/{sid}/approve", json={"option": "2"}, headers=auth).status_code == 200
    assert pane.sent == [("key", "Down"), ("key", "Enter")]
    pane.sent.clear()
    pane.screen = sign_in(LOGOS[1], on=2)
    assert client.post(f"/v1/sessions/{sid}/approve", json={"option": "2"}, headers=auth).status_code == 200
    assert pane.sent == [("key", "Enter")]


@pytest.mark.parametrize(
    "footer",
    [
        "tab to add notes | enter to submit answer | esc to interrupt",  # the binary's "to submit answer"
        "tab add notes · enter submit answer · esc interrupt",  # 0.177's other footers dropped "to"
        "Tab to add notes | Enter to submit answer | Esc to interrupt",
    ],
)
def test_its_question_is_read_with_either_footer(footer: str) -> None:
    rt = load_runtimes(None)["codex"]
    screen = screens.CODEX_QUESTION.replace(
        "tab to add notes | enter to submit answer | esc to interrupt", footer
    )  # fmt: skip
    found = rt.classify(screen)
    assert (found.state, found.rule) == (AgentState.NEEDS_ANSWER, "question")


@pytest.mark.parametrize(
    ("screen", "state"),
    [(IDLE, AgentState.IDLE), (WARNED, AgentState.IDLE), (BUSY, AgentState.BUSY), (WORKED, AgentState.IDLE)],
)
def test_its_composer_working_line_and_footers_read_as_before_and_no_footer_is_a_dialog(
    screen: str, state: AgentState
) -> None:
    found = load_runtimes(None)["codex"].classify(screen)
    assert found.state == state and found.menu is None
    assert found.state not in (AgentState.NEEDS_ANSWER, AgentState.NEEDS_PERMISSION, AgentState.NEEDS_TRUST)
