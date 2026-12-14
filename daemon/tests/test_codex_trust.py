"""Codex's folder trust (0.172 to 0.177.3, in a git repository): its default choice is to trust, so nothing
reaches the pane while it is up, approving moves to "Trust and continue" from where the cursor is, and saying
no quits (^c), never Escape ("back", to a screen of its own). Built from the PM's description of 0.177.3 and
the strings in its binary; the folder and names are made up."""

import textwrap
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.approval.auto import AutoApprover
from muxtower.mcp.session_tools import StartArgs
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.models import UpdateSession
from tests import screens
from tests.fakes import FakeTmux

FOLDER = "/srv/acme/plan-the-launch"
BODY = (
    "Trust this folder? Codex can read, edit, and run files here, subject to your permission settings. Folder "
    "settings can run code automatically, even without a model request. Continue only if you trust these files. "
    "Your trust decision will be saved."
)


def codex_trust(width: int, on_trust: bool = True, folder: str = FOLDER) -> str:
    """The dialog under Codex's logo, its text wrapped at the pane's width."""
    body = textwrap.wrap(BODY, width - 2)
    first, second = ("› ", "  ") if on_trust else ("  ", "› ")
    lines = [
        "  >_ OpenAI Codex (v0.177.3)",
        "",
        "  Folder access",
        f"  {folder}",
        "",
        *(f"  {line}" for line in body),
        "",
        f"{first}1. Trust and continue",
        f"{second}2. Back to Agent Command Center",
        "",
        "  enter continue · esc back · ^c quit",
    ]
    return "\n".join(lines) + "\n"


@pytest.mark.parametrize("width", [74, 120, 200, 313])
@pytest.mark.parametrize("upper", [False, True])
def test_it_is_read_at_any_width_and_case_with_its_folder(width: int, upper: bool) -> None:
    rt = load_runtimes(None)["codex"]
    screen = codex_trust(width)
    if upper:
        screen = screen.replace("Trust this folder?", "TRUST THIS FOLDER?").replace("Trust and", "TRUST AND")
    found = rt.classify(screen)
    assert (found.state, found.rule) == (AgentState.NEEDS_TRUST, "workspace-trust")
    assert found.detail == FOLDER
    assert found.menu is not None
    assert [o.label.lower() for o in found.menu.options] == ["trust and continue", "back to agent command center"]
    assert rt.choose_option(found.state, found.menu.options) is None  # never recommended: the owner's
    assert [s.key for s in rt.deny_keys(found.rule)] == ["C-c"]


def test_the_older_question_is_still_read_and_words_alone_are_no_dialog() -> None:
    rt = load_runtimes(None)["codex"]
    older = "> Do you trust the contents of this directory?\n› 1. Yes, continue\n  2. No, quit\n"
    assert rt.classify(older).state == AgentState.NEEDS_TRUST
    quoted = '• Codex asks "Trust this folder?" in a git repository.\n\n› Ask Codex to do anything\n'
    assert rt.classify(quoted).state != AgentState.NEEDS_TRUST  # the question quoted, no choice under it


def test_hooks_review_picks_nothing_for_the_owner_and_keeps_escape() -> None:
    rt = load_runtimes(None)["codex"]
    hooks = (
        "  Hooks need review\n  1 hook is new or changed. Hooks can run outside the sandbox after you trust them.\n\n"
        "› 1. Review hooks\n  2. Trust all and continue\n  3. Continue without trusting (hooks won't run)\n"
    )
    found = rt.classify(hooks)
    assert (found.state, found.rule) == (AgentState.NEEDS_TRUST, "hooks-review")
    assert found.menu is not None
    assert rt.choose_option(found.state, found.menu.options) is None  # the owner's choice, either way
    assert [s.key for s in rt.deny_keys(found.rule)] == ["Escape"]


def _adopt(app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, screen: str):  # type: ignore[no-untyped-def]
    pane = tmux.add_pane("default", "work", "codex")
    pane.screen = screen
    app.state.monitor.tick()
    return client.get("/v1/sessions", headers=auth).json()[0], pane


@pytest.mark.parametrize("width", [74, 200])
def test_trust_from_the_phone_is_option_one_from_the_cursor_and_no_is_quitting(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, width: int
) -> None:
    session, pane = _adopt(app, client, auth, tmux, codex_trust(width))
    sid = session["id"]
    assert (session["state"], session["needs_attention"]) == ("needs_trust", True)
    assert session["pending"]["detail"] == FOLDER and session["pending"]["recommended"] is None
    assert client.post(f"/v1/sessions/{sid}/approve", json={}, headers=auth).status_code == 409  # no blind trust
    assert pane.sent == []
    assert client.post(f"/v1/sessions/{sid}/approve", json={"option": "1"}, headers=auth).json()["option"] == "1"
    assert pane.sent == [("key", "Enter")]  # the cursor on it already
    pane.sent.clear()
    pane.screen = codex_trust(width, on_trust=False)  # moved to "Back": up to it, then Enter
    assert client.post(f"/v1/sessions/{sid}/approve", json={"option": "1"}, headers=auth).json()["option"] == "1"
    assert pane.sent == [("key", "Up"), ("key", "Enter")]
    pane.sent.clear()
    assert client.post(f"/v1/sessions/{sid}/deny", headers=auth).status_code == 200
    assert pane.sent == [("key", "C-c")]  # quit: never Escape ("back"), never a blind Enter (trust)


def test_nothing_reaches_the_pane_while_it_is_up(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    session, pane = _adopt(app, client, auth, tmux, codex_trust(120))
    sid = session["id"]
    client.patch(f"/v1/sessions/{sid}", json={"name": "Plan the launch"}, headers=auth)
    app.state.directory.titles.flush()
    sent = client.post(f"/v1/sessions/{sid}/input", json={"text": "Start with the README", "enter": True},
                       headers=auth)  # fmt: skip
    assert sent.status_code == 202  # held: its Enter would trust the folder
    assert pane.sent == []


def test_a_first_prompt_waits_while_it_is_up(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> None:
    app = make_app()
    started = tmux.started

    def trust_first(pane):  # type: ignore[no-untyped-def]
        tmux.pane(pane).screen = codex_trust(120)
        return started(pane)

    tmux.started = trust_first  # type: ignore[method-assign]
    app.state.mcp.session_tools.start_session(StartArgs(runtime="codex", cwd=str(tmp_path), prompt="Plan the launch"))
    app.state.monitor.tick()
    [pane] = [p for p in tmux.panes.values() if p.info.session_name.startswith("mxt-")]
    assert not any(kind == "key" and value == "Enter" for kind, value in pane.sent), pane.sent
    assert not any("Plan the launch" in value for _, value in pane.sent), pane.sent


def test_its_other_dialogs_still_take_text_and_say_so(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    session, pane = _adopt(app, client, auth, tmux, codex_trust(120))
    assert session["capabilities"]["holds_dialog_input"] is True  # the app shows what is sent as waiting
    pane.screen = screens.CODEX_PERMISSIONS
    app.state.monitor.tick()
    asks = client.get(f"/v1/sessions/{session['id']}", headers=auth).json()
    assert asks["state"] == "needs_permission" and asks["capabilities"]["holds_dialog_input"] is False
    sent = client.post(f"/v1/sessions/{session['id']}/input", json={"text": "Use the staging bucket", "enter": True},
                       headers=auth)  # fmt: skip
    assert sent.status_code == 204 and ("text", "Use the staging bucket") in pane.sent  # as before


def test_auto_approve_never_trusts_its_folder(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    session, pane = _adopt(app, client, auth, tmux, codex_trust(120))
    directory = app.state.directory
    directory.local.update(session["id"], UpdateSession(auto_approve=True))
    auto = AutoApprover(directory.approvals, app.state.mcp.session_tools.audit)
    assert not auto._eligible(session["id"])  # the owner's, from the phone
    pane.screen = screens.CODEX_PERMISSIONS
    app.state.monitor.tick()
    assert auto._eligible(session["id"])  # a permission: auto-approve's, as before
