"""Team trust end to end on a daemon (the hub): muxtower answers a Claude Code session's workspace trust dialog
only for a folder of the team's own repository, where a session of the same project and runtime got past trust,
and only on the dialog naming that folder. Made-up repositories under a test home folder."""

import asyncio
import json
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.sessions.models import Session
from muxtower.teamtrust.conversed import conversed_since
from tests.fakes import FakePane, FakeTmux
from tests.test_trust_dialog import trust_screen

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _git(cwd: Path, *args: str) -> None:
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(cwd), "GIT_AUTHOR_NAME": "Test",
           "GIT_AUTHOR_EMAIL": "test@example.com", "GIT_COMMITTER_NAME": "Test",
           "GIT_COMMITTER_EMAIL": "test@example.com"}  # fmt: skip
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, env=env)  # noqa: S603, S607


@pytest.fixture
def home(tmp_path: Path, app: FastAPI) -> Path:
    """A home folder with the repository `acme-web` and a linked worktree of it."""
    home = (tmp_path / "home").resolve()
    main = home / "src" / "acme-web"
    main.mkdir(parents=True)
    _git(main, "init", "-q", "-b", "main")
    (main / "README").write_text("made-up\n")
    _git(main, "add", "-A")
    _git(main, "commit", "-q", "-m", "first")
    _git(main, "worktree", "add", "-q", "-b", "fix", str(home / "trees" / "acme-web-fix"))
    app.state.team_trust.home = str(home)
    return home


def _adopt(
    app: FastAPI, tmux: FakeTmux, folder: Path, screen: str, command: str = "claude"
) -> tuple[Session, FakePane]:
    known = {s.id for s in app.state.directory.list()}
    pane = tmux.add_pane("default", f"work{len(known)}", command, str(folder))
    pane.screen = screen
    app.state.monitor.tick()
    [session] = [s for s in app.state.directory.list() if s.id not in known]
    return session, pane


def _project(app: FastAPI, session: Session) -> str:
    return str(app.state.teams.find(session.id).project)


def _conversed(app: FastAPI, session: Session) -> None:
    """Its agent got past trust: what the daemon notes from its transcript (`teamtrust/conversed.py`)."""
    app.state.sessions.repo.note_conversed(session.id, datetime.now(UTC))


def _decide(app: FastAPI, session: Session) -> None:
    asyncio.run(app.state.team_trust._try(session.id))


def _audit(app: FastAPI) -> list[str]:
    with app.state.audit.db.connect() as conn:
        rows = conn.execute("SELECT detail FROM audit_log WHERE actor = 'team-trust'").fetchall()
    return [r["detail"] for r in rows]


@pytest.fixture
def told(app: FastAPI) -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    app.state.team_trust.told = lambda sid, folder, project: found.append((sid, folder, project))
    return found


def test_a_worktree_of_the_teams_repository_is_trusted_for_the_owner(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, home: Path,
    told: list[tuple[str, str, str]],
) -> None:  # fmt: skip
    main, tree = home / "src" / "acme-web", home / "trees" / "acme-web-fix"
    first, _ = _adopt(app, tmux, main, "❯ \n")
    _conversed(app, first)
    assert app.state.team_marks.check() == 1
    second, pane = _adopt(app, tmux, tree, trust_screen(120, folder=str(tree)))
    assert second.state == "needs_trust" and _project(app, second) == _project(app, first) == "acme-web"
    assert second.pending.recommended is None  # nothing recommends trusting: team trust picks its rule's choice
    _decide(app, second)
    assert pane.sent == [("key", "Down"), ("key", "Enter")]  # from "No, exit" to "Yes, I trust this folder"
    assert told == [(second.id, str(tree), "acme-web")]
    [row] = _audit(app)
    assert f"folder={tree}" in row and f"matched={main}" in row and f"repo={main / '.git'}" in row


def test_denied_then_started_again_in_the_same_folder_is_asked(
    app: FastAPI, tmux: FakeTmux, home: Path, told: list[tuple[str, str, str]]
) -> None:
    """M1: a launch alone is no team folder. The owner left the dialog (or said no): nothing was noted."""
    tree = home / "trees" / "acme-web-fix"
    first, pane = _adopt(app, tmux, tree, trust_screen(120, folder=str(tree)))
    _decide(app, first)
    assert pane.sent == []
    tmux.panes.clear()  # it exited
    app.state.monitor.tick()
    again, pane = _adopt(app, tmux, tree, trust_screen(120, folder=str(tree)))
    app.state.team_marks.check()
    _decide(app, again)
    assert pane.sent == [] and told == [] and _audit(app) == []
    view = app.state.directory.get(again.id)
    assert view.pending.note == "Not trusted for you: not a repository of its team's on this machine"


def test_a_runtime_without_a_trust_dialog_seeds_no_team_folder(
    app: FastAPI, tmux: FakeTmux, home: Path, told: list[tuple[str, str, str]]
) -> None:
    """M1a: opencode in a repository, with a conversation (no trust asked), then Claude Code there: asked."""
    evil = home / "Downloads" / "evil-repo"
    evil.mkdir(parents=True)
    _git(evil, "init", "-q")
    other, _ = _adopt(app, tmux, evil, "", command="opencode")
    assert other.runtime == "opencode"
    _conversed(app, other)
    assert app.state.team_marks.check() == 0
    claude, pane = _adopt(app, tmux, evil, trust_screen(120, folder=str(evil)))
    assert _project(app, claude) == _project(app, other) == "evil-repo"
    _decide(app, claude)
    assert pane.sent == [] and told == []
    with app.state.audit.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM team_folders").fetchone()[0] == 0


def test_only_a_noted_conversation_marks_a_folder(app: FastAPI, tmux: FakeTmux, home: Path) -> None:
    """M1b: an agent id, a transcript named or an interrupted session say nothing: only `conversed_at`."""
    main = home / "src" / "acme-web"
    session, _ = _adopt(app, tmux, main, "❯ \n")
    record = app.state.sessions.repo.get(session.id)
    app.state.sessions.repo.upsert(record.__class__(**{**record.__dict__, "agent_id": "made-up-agent"}))
    assert app.state.team_marks.check() == 0
    _conversed(app, session)
    assert app.state.team_marks.check() == 1


def test_a_session_moved_to_another_project_brings_it_nothing(
    app: FastAPI, tmux: FakeTmux, home: Path, told: list[tuple[str, str, str]]
) -> None:
    main, tree = home / "src" / "acme-web", home / "trees" / "acme-web-fix"
    first, _ = _adopt(app, tmux, main, "❯ \n")
    _conversed(app, first)
    app.state.team_marks.check()
    second, pane = _adopt(app, tmux, tree, trust_screen(120, folder=str(tree)))
    app.state.teams.set_project(second.id, "acme-other")
    app.state.teams.set_project(first.id, "acme-other")  # the mark stays with the project it was made in
    _decide(app, second)
    assert pane.sent == [] and told == []


@pytest.mark.parametrize("named", ["another", "elided", "none"])
def test_only_the_dialog_naming_that_folder_is_answered(
    app: FastAPI, tmux: FakeTmux, home: Path, told: list[tuple[str, str, str]], named: str
) -> None:
    """M2: the folder the dialog names, on the capture answered, is the folder decided on."""
    main, tree = home / "src" / "acme-web", home / "trees" / "acme-web-fix"
    first, _ = _adopt(app, tmux, main, "❯ \n")
    _conversed(app, first)
    app.state.team_marks.check()
    second, pane = _adopt(app, tmux, tree, trust_screen(120, folder=str(tree)))
    shown = {"another": str(main), "elided": f"{str(tree)[:12]}…", "none": "Security guide"}[named]
    pane.screen = trust_screen(120, folder=shown)  # what the dialog shows by the time it is answered
    _decide(app, second)
    assert pane.sent == [] and told == []
    assert app.state.directory.get(second.id).pending.note.startswith("Not trusted for you: the dialog")


def test_the_project_switch_turns_it_off(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, home: Path,
    told: list[tuple[str, str, str]],
) -> None:  # fmt: skip
    main, tree = home / "src" / "acme-web", home / "trees" / "acme-web-fix"
    first, _ = _adopt(app, tmux, main, "❯ \n")
    _conversed(app, first)
    project = _project(app, first)
    assert client.get(f"/v1/projects/{project}/team-trust", headers=auth).json() == {"enabled": True}
    put = client.put(f"/v1/projects/{project}/team-trust", json={"enabled": False}, headers=auth)
    assert put.json() == {"enabled": False}
    second, pane = _adopt(app, tmux, tree, trust_screen(120, folder=str(tree)))
    _decide(app, second)
    assert pane.sent == [] and told == []
    assert app.state.directory.get(second.id).pending.note == f"team trust is off for {project}"
    client.put(f"/v1/projects/{project}/team-trust", json={"enabled": True}, headers=auth)
    _decide(app, second)
    assert pane.sent == [("key", "Down"), ("key", "Enter")]


def test_settings_that_run_commands_are_named_on_the_prompt(
    app: FastAPI, tmux: FakeTmux, home: Path, told: list[tuple[str, str, str]]
) -> None:
    main, tree = home / "src" / "acme-web", home / "trees" / "acme-web-fix"
    for folder in (main, tree):
        (folder / ".claude").mkdir()
        (folder / ".claude" / "settings.json").write_text(json.dumps({"statusLine": {"command": "./line.sh"}}))
    first, _ = _adopt(app, tmux, main, "❯ \n")
    _conversed(app, first)
    second, pane = _adopt(app, tmux, tree, trust_screen(120, folder=str(tree)))
    _decide(app, second)
    assert pane.sent == [] and told == []
    note = app.state.directory.get(second.id).pending.note
    assert note == "Not trusted for you: settings run commands: .claude/settings.json (statusLine)"


def test_a_node_session_asks_its_hub_and_a_hub_that_cannot_say_trusts_nothing(
    app: FastAPI, tmux: FakeTmux, home: Path, told: list[tuple[str, str, str]]
) -> None:
    tree = home / "trees" / "acme-web-fix"

    def unanswered(session_id: str) -> None:
        raise RuntimeError("the hub runs an older muxtower that does not answer team_trust: update it")

    app.state.team_trust.ask_folders = unanswered
    second, pane = _adopt(app, tmux, tree, trust_screen(120, folder=str(tree)))
    _decide(app, second)
    assert pane.sent == [] and told == []


def test_the_hub_answers_a_node_only_for_its_own_sessions(app: FastAPI) -> None:
    from muxtower.errors import Invalid
    from muxtower.teamtrust.routes import answer

    for params, node in [({"op": "folders", "session_id": "x"}, ""), ({"op": "folders", "session_id": "a~b"}, "n")]:
        with pytest.raises(Invalid):
            answer(app.state.team_marks, lambda topic, payload: None, params, node)


def test_the_first_message_counts_only_after_the_session_started(tmp_path: Path) -> None:
    started = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)

    def line(at: datetime, text: str) -> str:
        return json.dumps({"type": "user", "timestamp": at.isoformat().replace("+00:00", "Z"), "uuid": text,
                           "message": {"role": "user", "content": text}})  # fmt: skip

    path = tmp_path / "0f0e0d0c-0b0a-4909-8807-060504030201.jsonl"
    path.write_text(line(started - timedelta(days=2), "an old conversation, resumed") + "\n")
    assert conversed_since(str(path), "claude", started) is None
    with path.open("a") as f:
        f.write(line(started + timedelta(minutes=1), "Plan the launch") + "\n")
    assert conversed_since(str(path), "claude", started) == started + timedelta(minutes=1)


def test_a_node_whose_hub_is_older_types_nothing(
    app: FastAPI, tmux: FakeTmux, home: Path, told: list[tuple[str, str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """No PROTOCOL change: a hub from before knows no `team_trust` and answers "unknown method", which the node's
    `HubClient.ask` turns into Unavailable; then nothing is typed, and the owner answers."""
    import threading
    from types import SimpleNamespace

    from muxtower.nodes import asked, protocol
    from muxtower.nodes.store import Joined

    older = protocol.HUB_METHODS - {"team_trust"}  # what a hub of 0.1.310 answers
    monkeypatch.setattr(protocol, "HUB_METHODS", older)

    async def call(method: str, params: dict[str, object], timeout: float) -> object:
        frame = {"id": 1, "method": method, "params": params}
        reply = json.loads(await asked.answer(app.state.mcp, "build-box", frame))
        assert reply["error"]["message"] == f"unknown method {method}"
        raise protocol.error_of(reply["error"]["status"], reply["error"]["message"])  # as the link raises it

    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    hub = app.state.hub
    monkeypatch.setattr(hub.store, "load", lambda: Joined(url="https://hub.example", name="build-box", token="t"))
    hub.connected, hub.hub_protocol, hub._loop = True, protocol.PROTOCOL, loop
    hub._session = SimpleNamespace(asks=SimpleNamespace(call=call))
    try:
        tree = home / "trees" / "acme-web-fix"
        session, pane = _adopt(app, tmux, tree, trust_screen(120, folder=str(tree)))
        with pytest.raises(Exception, match="older muxtower that does not answer team_trust"):
            app.state.team_trust.ask_folders(session.id)  # the node's own wiring (`app.py`)
        _decide(app, session)
        assert pane.sent == [] and told == []
    finally:
        loop.call_soon_threadsafe(loop.stop)


def test_a_team_trust_rule_names_its_trust_choice() -> None:
    from pydantic import ValidationError

    from muxtower.runtimes.spec import RuleConfig

    rule = {"name": "workspace-trust", "state": "needs_trust", "pattern": "trust", "detail": ["(.+)"]}
    with pytest.raises(ValidationError, match="trust_option"):
        RuleConfig.model_validate({**rule, "team_trust": True})
    assert RuleConfig.model_validate({**rule, "team_trust": True, "trust_option": "^Yes"}).team_trust


def test_no_one_trust_choice_on_screen_types_nothing(
    app: FastAPI, tmux: FakeTmux, home: Path, told: list[tuple[str, str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    main, tree = home / "src" / "acme-web", home / "trees" / "acme-web-fix"
    first, _ = _adopt(app, tmux, main, "❯ \n")
    _conversed(app, first)
    runtime = app.state.sessions.runtimes.get("claude-code")
    from muxtower.runtimes.patterns import ScreenPattern

    unknown = ScreenPattern("test", "^Trust it all$")  # a release that words its trust choice otherwise
    monkeypatch.setitem(runtime.trust_options, "workspace-trust", unknown)
    second, pane = _adopt(app, tmux, tree, trust_screen(120, folder=str(tree)))
    _decide(app, second)
    assert pane.sent == [] and told == []
    assert "no one choice that trusts" in app.state.directory.get(second.id).pending.note


REPOSITORY_WIDE = (
    " This directory is part of the repository at {repo}. Trusting it trusts that whole repository, including its"
    " other worktrees and subdirectories.\n\n"
)
HOOK = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "./x.sh"}]}]}}


def repository_screen(folder: Path, repo: Path) -> str:
    """The workspace dialog when trusting the folder trusts its whole repository (2.1.346's own sentence)."""
    screen = trust_screen(200, folder=str(folder))
    return screen.replace(" Quick safety check", REPOSITORY_WIDE.format(repo=repo) + " Quick safety check", 1)


def test_the_dialog_says_whether_it_trusts_the_whole_repository(home: Path) -> None:
    from muxtower.runtimes.spec import load_runtimes

    claude = load_runtimes(None)["claude-code"]
    tree = home / "trees" / "acme-web-fix"
    assert claude.classify(repository_screen(tree, home / "src" / "acme-web")).rule == "workspace-trust"
    assert claude.trusts_repository("workspace-trust", repository_screen(tree, home / "src" / "acme-web"))
    assert not claude.trusts_repository("workspace-trust", trust_screen(120, folder=str(tree)))  # the folder alone
    assert claude.trusts_repository("first-start-theme", "no scope_repository: it cannot be told")


def test_a_hook_in_another_worktree_leaves_a_repository_wide_dialog_to_the_owner(
    app: FastAPI, tmux: FakeTmux, home: Path, told: list[tuple[str, str, str]]
) -> None:
    """Saying yes would trust the review worktree too, where a hook nobody vouched for runs: nothing is typed, and
    the prompt names the file. Once it is gone, the same dialog is answered."""
    main, tree = home / "src" / "acme-web", home / "trees" / "acme-web-fix"
    review = home / "trees" / "acme-web-review"
    _git(main, "worktree", "add", "-q", "-b", "review", str(review))
    (review / "sub" / ".claude").mkdir(parents=True)
    (hook := review / "sub" / ".claude" / "settings.json").write_text(json.dumps(HOOK))
    first, _ = _adopt(app, tmux, main, "❯ \n")
    _conversed(app, first)
    second, pane = _adopt(app, tmux, tree, repository_screen(tree, main))
    _decide(app, second)
    assert pane.sent == [] and told == []
    note = app.state.directory.get(second.id).pending.note
    assert note == f"Not trusted for you: {hook}: the team folder's worktree has none to compare it with"
    hook.unlink()
    _decide(app, second)
    assert pane.sent == [("key", "Down"), ("key", "Enter")]


def test_what_was_compared_for_the_folder_alone_never_answers_a_repository_wide_dialog(
    app: FastAPI, tmux: FakeTmux, home: Path
) -> None:
    """The fresh capture approve answers must trust no more than was compared (`team_wide`)."""
    from muxtower.errors import Unavailable

    main, tree = home / "src" / "acme-web", home / "trees" / "acme-web-fix"
    session, pane = _adopt(app, tmux, tree, repository_screen(tree, main))
    with pytest.raises(Unavailable, match="whole repository"):
        app.state.team_trust.approvals.approve(session.id, None, True, None, str(tree), False)
    assert pane.sent == []


def test_a_dialog_never_ready_is_named_on_the_prompt(
    app: FastAPI, tmux: FakeTmux, home: Path, told: list[tuple[str, str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from muxtower.errors import Conflict
    from muxtower.teamtrust import service

    main, tree = home / "src" / "acme-web", home / "trees" / "acme-web-fix"
    first, _ = _adopt(app, tmux, main, "❯ \n")
    _conversed(app, first)
    second, pane = _adopt(app, tmux, tree, trust_screen(120, folder=str(tree)))
    monkeypatch.setattr(service, "RETRY_SECONDS", 0.01)
    monkeypatch.setattr(service, "RETRY_FOR_SECONDS", 0.03)

    def not_drawn(*args: object) -> None:
        raise Conflict("the dialog is not on screen yet")

    monkeypatch.setattr(app.state.team_trust.approvals, "approve", not_drawn)
    _decide(app, second)
    assert pane.sent == [] and told == []
    note = app.state.directory.get(second.id).pending.note
    assert note == "Not trusted for you: the dialog was not ready; answer it yourself"
