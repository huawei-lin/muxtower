"""Claude Code 2.1.346 draws its footers in lower case ("enter to confirm · esc to cancel"), where earlier versions
wrote "Enter to confirm · Esc to cancel". A rule that matched the footer's case read the workspace trust dialog
as an idle agent: what waited for idle was typed into it, and its Enter chose the default "No, exit". Every
footer fragment of the rules is matched in either case; the trust dialog waits on the owner, nothing is typed
into it, and an agent that exits as it starts is an error with what it said."""

import re
import textwrap
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import muxtower
from muxtower.approval.auto import AutoApprover
from muxtower.errors import Conflict
from muxtower.mcp.session_tools import StartArgs
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.models import UpdateSession
from tests import screens
from tests.fakes import FakeTmux

FOLDER = "/srv/acme/plan-the-launch"

# As Claude Code 2.1.346 draws it on a first start in a folder never trusted (the PM's capture, at 200x50,
# `capture-pane -p -J`, the folder made up), below a full-width rule. `{no}`/`{yes}`: the cursor's column.
TRUST_2_1_346 = """\
 Accessing workspace:

 {folder}

 Quick safety check: Is this a project you created or one you trust? (Like your own code, a well-known \
open source project, or work from your team). If not, take a moment to review what's in this folder first.

 Claude Code'll be able to read, edit, and execute files here.

 Security guide

 {no} No, exit
 {yes} Yes, I trust this folder

 enter to confirm · esc to cancel"""

# What it says as it exits when the owner answers no (or Enter took the default): exit code 1.
NOT_TRUSTED = """\
Claude Code didn't start because this folder isn't trusted.
Run claude again and choose Yes, or run it in another folder."""


def trust_screen(width: int, on_yes: bool = False, folder: str = FOLDER) -> str:
    """The dialog wrapped at a pane's width, as tmux shows it there."""
    text = TRUST_2_1_346.format(folder=folder, no=" " if on_yes else "❯", yes="❯" if on_yes else " ")
    lines = ["─" * width]
    for line in text.splitlines():
        lines += textwrap.wrap(line, width, drop_whitespace=False, replace_whitespace=False) or [""]
    return "\n".join(lines) + "\n"


def claude():  # type: ignore[no-untyped-def]
    return load_runtimes(None)["claude-code"]


@pytest.mark.parametrize("width", [74, 120, 200, 313])
def test_the_2_1_346_trust_dialog_waits_on_the_owner_at_any_width(width: int) -> None:
    found = claude().classify(trust_screen(width))
    assert (found.state, found.rule) == (AgentState.NEEDS_TRUST, "workspace-trust")
    assert found.detail == FOLDER  # the folder, past the blank line under "Accessing workspace:"


def _lower_footers(screen: str) -> str:
    """A screen as 2.1.346 draws its footers: the key names in lower case."""
    return re.sub(r"\b(?:Enter|Esc|Tab|Space)(?=[ \t]+to\b)", lambda m: m.group(0).lower(), screen)


# Each Claude Code screen with a footer, and what it is. Against 2.1.346's lower case the rules before read the
# first three as an idle agent, and the others as the generic dialog: the MCP server's trust lost its state,
# the login select its login, the question and the auto-mode tip their own rules.
FOOTERS = {
    "TRUST": (AgentState.NEEDS_TRUST, "workspace-trust"),
    "LOGIN_CODE": (AgentState.NEEDS_ANSWER, "login-code"),
    "ONBOARD_CODE": (AgentState.NEEDS_ANSWER, "login-code"),
    "MCP_TRUST": (AgentState.NEEDS_TRUST, "mcp-server-trust"),
    "LOGIN_SELECT": (AgentState.NEEDS_ANSWER, "first-start-login"),
    "QUESTION": (AgentState.NEEDS_ANSWER, "question"),
    "CLAUDE_QUESTION_PREVIEWS": (AgentState.NEEDS_ANSWER, "question"),
    "DIALOG_TEACH_AUTO_MODE": (AgentState.NEEDS_ANSWER, "teach-auto-mode"),
    "AUTO_MODE_TIP": (AgentState.NEEDS_ANSWER, "teach-auto-mode"),
    "DIALOG_MODEL": (AgentState.NEEDS_ANSWER, "dialog-footer"),
    "DIALOG_RESUME": (AgentState.NEEDS_ANSWER, "dialog-footer"),
    "DIALOG_TRUST_FILES": (AgentState.NEEDS_ANSWER, "dialog-footer"),
}


@pytest.mark.parametrize("name", sorted(FOOTERS))
def test_a_footer_in_either_case_is_the_same_dialog(name: str) -> None:
    drawn = getattr(screens, name)
    lower = _lower_footers(drawn)
    assert lower != drawn  # it has a footer to lower
    for screen in (drawn, lower):
        found = claude().classify(screen)
        assert (found.state, found.rule) == FOOTERS[name]


def test_the_trust_rule_matches_its_footer_in_lower_case_only_where_the_dialog_is() -> None:
    # The same words quoted in the conversation above the input box are no dialog.
    quoted = "● It asked: Yes, I trust this folder — enter to confirm · esc to cancel\n\n" + screens.IDLE_BOX
    assert claude().classify(quoted).state != AgentState.NEEDS_TRUST


def _adopt(app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, screen: str):  # type: ignore[no-untyped-def]
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screen
    app.state.monitor.tick()
    return client.get("/v1/sessions", headers=auth).json()[0], pane


@pytest.mark.parametrize("width", [74, 200])
def test_trust_from_the_phone_moves_to_yes_then_confirms_and_dont_is_escape(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, width: int
) -> None:
    session, pane = _adopt(app, client, auth, tmux, trust_screen(width))
    assert (session["state"], session["needs_attention"]) == ("needs_trust", True)
    assert session["pending"]["detail"] == FOLDER
    assert [o["label"] for o in session["pending"]["options"]] == ["No, exit", "Yes, I trust this folder"]
    assert session["pending"]["recommended"] is None  # muxtower never recommends trusting
    blind = client.post(f"/v1/sessions/{session['id']}/approve", json={}, headers=auth)
    assert blind.status_code == 409 and pane.sent == []  # nothing picked for the owner
    approved = client.post(f"/v1/sessions/{session['id']}/approve", json={"option": "2"}, headers=auth)
    assert approved.status_code == 200 and approved.json()["option"] == "2"
    assert pane.sent == [("key", "Down"), ("key", "Enter")]  # from "No, exit", the default, to Yes: never a digit
    pane.sent.clear()
    pane.screen = trust_screen(width, on_yes=True)  # the cursor already on Yes: Enter alone
    client.post(f"/v1/sessions/{session['id']}/approve", json={"option": "2"}, headers=auth)
    assert pane.sent == [("key", "Enter")]
    pane.sent.clear()
    assert client.post(f"/v1/sessions/{session['id']}/deny", headers=auth).status_code == 200
    assert pane.sent == [("key", "Escape")]  # Don't: it exits, as "No, exit" would


def test_nothing_reaches_the_pane_while_the_trust_dialog_is_up(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    session, pane = _adopt(app, client, auth, tmux, trust_screen(120))
    sid = session["id"]
    client.patch(f"/v1/sessions/{sid}", json={"name": "Plan the launch"}, headers=auth)  # a /rename waits for idle
    app.state.directory.titles.flush()
    sent = client.post(f"/v1/sessions/{sid}/input", json={"text": "Start with the README", "enter": True},
                       headers=auth)  # fmt: skip
    assert sent.status_code == 202  # held: a message typed into a dialog would be an answer
    assert pane.sent == []  # no text, no Enter: its default would have been "No, exit"
    pane.screen = screens.IDLE_BOX  # trusted (by the owner): the agent at its input box
    app.state.monitor.tick()
    app.state.directory.titles.flush()
    assert ("text", "/rename Plan the launch") in pane.sent


def test_an_agent_that_exits_as_it_starts_is_an_error_with_what_it_said_mcp(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    tools = make_app().state.mcp.session_tools
    tmux.exits_with = NOT_TRUSTED
    with pytest.raises(Conflict) as raised:
        tools.start_session(StartArgs(cwd=str(tmp_path), prompt="Plan the launch"))
    said = raised.value.response.detail
    assert "Started" not in said and "exited as it started" in said
    assert "didn't start because this folder isn't trusted" in said and "choose Yes" in said


def test_an_agent_that_exits_as_it_starts_is_an_error_with_what_it_said_api(
    client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    tmux.exits_with = NOT_TRUSTED
    answer = client.post("/v1/sessions", json={"runtime": "claude", "cwd": str(tmp_path)}, headers=auth)
    assert answer.status_code == 409
    assert "didn't start because this folder isn't trusted" in answer.json()["detail"]
    assert client.get("/v1/sessions", headers=auth).json() == []  # nothing left listed as started


@pytest.mark.parametrize(
    "line",
    [
        "✻ Thinking… (12s · Esc to interrupt)",  # its working line with the key capitalised
        "  Shift+Tab to cycle · Esc to interrupt",  # the status bar under a hidden box, capitalised
    ],
)
def test_a_capitalised_working_line_is_no_dialog(line: str) -> None:
    for drawn in (line, line.replace("Esc", "esc").replace("Shift+Tab", "shift+tab")):
        found = claude().classify(drawn + "\n")
        assert found.kind is None and found.state != AgentState.NEEDS_ANSWER, drawn


def test_auto_approve_never_answers_a_trust_prompt_even_when_the_owners_copy_says_so(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path
) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = trust_screen(120)
    app.state.monitor.tick()
    directory = app.state.directory
    [session] = directory.list()
    directory.local.update(session.id, UpdateSession(auto_approve=True))
    auto = AutoApprover(directory.approvals, app.state.mcp.session_tools.audit)
    assert not auto._eligible(session.id)  # a folder to trust: the owner's, from the phone
    pane.screen = screens.PERMISSION
    app.state.monitor.tick()
    assert auto._eligible(session.id)  # a tool's permission: auto-approve's, as before
    for name in ("claude-code", "codex"):  # neither runtime trusts on its own; nor can an owner's file (S1)
        assert AgentState.NEEDS_TRUST not in load_runtimes(None)[name].config.auto_approve_states
    shipped = (Path(muxtower.__file__).parent / "runtimes" / "defaults" / "claude-code.toml").read_text()
    copy = shipped.replace('auto_approve_states = ["needs_permission"]',
                           'auto_approve_states = ["needs_permission", "needs_trust"]')  # fmt: skip
    for text in (copy, "replace = true\n" + copy):
        (tmp_path / "claude-code.toml").write_text(text)
        assert AgentState.NEEDS_TRUST not in load_runtimes(tmp_path)["claude-code"].config.auto_approve_states
