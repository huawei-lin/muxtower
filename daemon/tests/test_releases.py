"""Tasks to a session whose last turn failed (`teams/releases.py`): held, then one let through when its error may have
passed, or once the owner presses Try again; never two for one failure, never into a box that may hold something."""

import threading
import time
from collections import deque
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.agents.accounts import Accounts
from muxtower.agents.sign_ins import SignIns
from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.errors import BoxTaken, InputDisabled
from muxtower.infra.db import Database
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState as S
from muxtower.sessions.failures import FailedTurn, prompt_digest
from muxtower.sessions.models import CreateSession, PendingAction, TurnError
from muxtower.sessions.watches import Told, Watcher
from muxtower.sources.codex.ports import Message
from muxtower.teams.releases import AFTER_RESET, WAITS, Releases
from muxtower.teams.repository import SqliteTaskRepository
from muxtower.terminal.models import SendInput
from tests.fakes import FakePane, FakeTmux
from tests.test_codex_source import THREAD, FakeAppServer, _client
from tests.test_task_box import typed
from tests.test_teams import _rpc, _tool

T0 = datetime(2026, 1, 5, 12, tzinfo=UTC)
EMPTY = "• Done.\n\n› \x1b[2mAsk Codex to do anything\x1b[22m\n\n  status"


def minutes(n: float) -> timedelta:
    return timedelta(minutes=n)


def failing(kind: ErrorKind | None, since: datetime = T0, resets_at: datetime | None = None) -> Any:
    error = TurnError(kind=kind, since=since) if kind else None
    pending = PendingAction(state=S.ERROR, resets_at=resets_at, error=error)
    return SimpleNamespace(id="w", state=S.ERROR, pending=pending, offline=False)


def in_state(state: S) -> Any:
    return SimpleNamespace(id="w", state=state, pending=None, offline=False)


@pytest.fixture
def db(tmp_path: Path) -> Database:
    db = Database(tmp_path / "t.db")
    db.migrate()
    return db


def at(releases: Releases, when: datetime) -> Releases:
    releases.now = lambda: when
    return releases


@pytest.mark.parametrize(
    "kind", [ErrorKind.RATE_LIMITED, ErrorKind.CONNECTION, ErrorKind.UNKNOWN, ErrorKind.USAGE_LIMIT]
)
def test_what_passes_by_itself_is_tried_again_later_each_time(db: Database, kind: ErrorKind) -> None:
    releases, since = Releases(SqliteTaskRepository(db)), T0
    for wait in (*WAITS, WAITS[-1]):
        assert not at(releases, since + wait - minutes(0.1)).due(failing(kind, since))
        releases = Releases(SqliteTaskRepository(db))  # a restart does not start its waits again
        now = since + wait
        assert at(releases, now).due(failing(kind, since))
        releases.released(failing(kind, since))
        assert not releases.due(failing(kind, since))
        releases.look(lambda _: in_state(S.BUSY))
        since = now + minutes(1)  # and that turn failed too
    releases.look(lambda _: in_state(S.IDLE))  # a turn that ended well
    assert not at(releases, since + WAITS[0] - minutes(0.1)).due(failing(kind, since))
    assert at(releases, since + WAITS[0]).due(failing(kind, since))


def test_a_usage_limit_waits_for_its_reset(db: Database) -> None:
    releases, resets = Releases(SqliteTaskRepository(db)), T0 + minutes(90)
    limited = failing(ErrorKind.USAGE_LIMIT, resets_at=resets)
    assert not at(releases, resets).due(limited)
    assert at(releases, resets + AFTER_RESET).due(limited)
    past = failing(ErrorKind.USAGE_LIMIT, T0 + minutes(200), resets_at=resets)  # a reset time already gone
    assert not at(releases, T0 + minutes(204)).due(past)
    assert at(releases, T0 + minutes(205)).due(past)


@pytest.mark.parametrize("kind", [ErrorKind.LOGIN_REQUIRED, ErrorKind.SUBSCRIPTION, None])
def test_what_a_person_ends_and_what_is_not_known_never_goes_by_time(db: Database, kind: ErrorKind | None) -> None:
    releases = at(Releases(SqliteTaskRepository(db)), T0 + timedelta(days=30))
    assert not releases.due(failing(kind))
    assert releases.ask(failing(kind)) is (kind is not None)  # an older node's: nothing to ask
    assert releases.due(failing(kind)) is (kind is not None)


def test_try_again_lets_one_through_however_it_races(db: Database) -> None:
    releases, session = at(Releases(SqliteTaskRepository(db)), T0), failing(ErrorKind.RATE_LIMITED)
    assert releases.ask(session) and releases.ask(session)  # two taps
    assert releases.due(session)
    releases.ask(session)  # a tap while the task is typed
    releases.released(session)
    assert not releases.due(session)
    releases.ask(session)  # and one right after: its turn does not show yet
    assert not releases.due(session)
    assert at(releases, T0 + minutes(1)).ask(session) and releases.due(session)  # nothing came of it: asked anew
    releases.look(lambda _: in_state(S.BUSY))  # it works again: what was asked is over
    assert not releases.due(session)
    releases.ask(session)
    assert not releases.due(failing(ErrorKind.RATE_LIMITED, T0 + minutes(2)))  # a later failure was not asked about


@pytest.mark.parametrize("kind", [ErrorKind.LOGIN_REQUIRED, ErrorKind.RATE_LIMITED])
def test_try_again_right_after_a_release_counts_once_that_one_failed(db: Database, kind: ErrorKind) -> None:
    seconds = lambda n: T0 + timedelta(seconds=n)  # noqa: E731
    releases = at(Releases(SqliteTaskRepository(db)), T0)
    releases.ask(failing(kind))
    releases.released(failing(kind))
    again = failing(kind, seconds(3))  # its turn failed at once
    at(releases, seconds(20))
    assert not releases.due(again)
    assert releases.ask(again) and releases.due(again)


def test_try_again_while_the_last_one_shows_no_turn_waits_for_it(db: Database) -> None:
    releases, session = at(Releases(SqliteTaskRepository(db)), T0), failing(ErrorKind.LOGIN_REQUIRED)
    releases.ask(session)
    releases.released(session)
    assert at(releases, T0 + timedelta(seconds=20)).ask(session) and not releases.due(session)
    assert at(releases, T0 + timedelta(seconds=31)).due(session)  # nothing came of that one


# --- through the daemon -----------------------------------------------------------------------


class Team:
    def __init__(self, app: FastAPI, client: TestClient, tmux: FakeTmux, folder: Path) -> None:
        make = app.state.sessions.create
        lead = make(CreateSession(runtime="claude", cwd=str(folder), name="lead"))
        self.worker = make(CreateSession(runtime="codex", cwd=str(folder), name="worker"))
        panes = {p.info.session_name: p for p in tmux.panes.values()}
        self.pane: FakePane = panes[self.worker.tmux_session]
        self.pane.screen = EMPTY
        self.token = str(panes[lead.tmux_session].env["MUXTOWER_MCP_TOKEN"])
        self.worker_token = str(self.pane.env["MUXTOWER_MCP_TOKEN"])
        self.app, self.client, self.tasks = app, client, app.state.team_tasks
        _tool(client, self.token, "set_role", role="worker", session_id=self.worker.id)

    def fails(self, kind: ErrorKind, ago: float = 0) -> None:
        svc = self.app.state.sessions
        live, record = svc.live_of(self.worker.id), svc.record(self.worker.id)
        since = datetime.now(UTC) - minutes(ago)
        live.failure = FailedTurn(kind, time.monotonic() - ago * 60, "Slow down.", since=since)
        svc.refresh(record, live, S.IDLE)

    def works(self) -> None:
        svc = self.app.state.sessions
        live = svc.live_of(self.worker.id)
        live.failure = None
        svc.refresh(svc.record(self.worker.id), live, S.ERROR)

    def sends(self, *texts: str) -> None:
        for text in texts:
            _tool(self.client, self.token, "send_task", to=self.worker.id, text=text)

    def typed(self) -> list[str]:
        self.tasks.deliver()
        return [text.rsplit("] ", 1)[1] for text in typed(self.pane)]


@pytest.fixture
def team(app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path) -> Team:
    return Team(app, client, tmux, tmp_path)


def test_its_tasks_wait_and_say_why_and_one_goes_when_due(team: Team, auth: dict[str, str]) -> None:
    team.fails(ErrorKind.RATE_LIMITED)
    team.sends("one", "two")
    assert team.typed() == []
    held = team.client.get(f"/v1/sessions/{team.worker.id}/tasks", headers=auth).json()
    assert held[1]["held_reason"] == "error" and "last turn failed" in held[1]["held_note"]
    team.tasks.releases.now = lambda: datetime.now(UTC) + minutes(6)
    assert team.typed() == ["one"]
    assert team.typed() == ["one"]  # the rest wait for how it ends
    team.works()
    assert team.typed() == ["one", "two"]


@pytest.mark.parametrize(
    "screen",
    [
        "• Done.\n\n› half a draft\n\n  status",
        "• Done.\n\n› \n\n  a draft, or the status line",
        "• Done.\n\nsomething else",  # no input box known to show
        "• Done.\n\n› 1. fix it\n\n  status",
        "Would you like to run it?\n\n› 1. Yes\n  2. No\n\n  Press enter to confirm or esc to cancel",
    ],
)
def test_a_due_task_is_typed_only_into_an_empty_box(team: Team, screen: str) -> None:
    team.fails(ErrorKind.CONNECTION, ago=10)
    team.pane.screen = screen
    team.sends("one")
    assert team.typed() == []
    team.pane.screen = EMPTY
    assert team.typed() == ["one"]


@pytest.mark.parametrize("failed", [False, True])
@pytest.mark.parametrize(
    "box",
    [
        "\x1b[2m›\x1b[0m \x1b[2mShutting down...\x1b[0m",
        "\x1b[1m›\x1b[0m \x1b[2mViewing sub-agent — direct input is disabled\x1b[0m",
    ],
)
def test_a_box_that_takes_no_message_holds_the_task_and_says_why(
    team: Team, auth: dict[str, str], box: str, failed: bool
) -> None:
    if failed:
        team.fails(ErrorKind.CONNECTION, ago=10)  # one is due
    team.pane.screen = f"• Done.\n\n{box}\n\n  status"
    team.sends("one")
    assert team.typed() == []
    [held] = team.client.get(f"/v1/sessions/{team.worker.id}/tasks", headers=auth).json()
    assert held["held_reason"] == "input_disabled" and "takes no messages now" in held["held_note"]
    team.pane.screen = EMPTY
    assert team.typed() == ["one"]


def test_a_command_and_the_owners_own_words_go_into_any_box(team: Team) -> None:
    """A sub-agent's view takes some commands, and answers the owner itself."""
    team.pane.screen = "• Done.\n\n› \x1b[2mViewing sub-agent — direct input is disabled\x1b[0m\n\n  status"
    send = team.app.state.directory.send_input
    send(team.worker.id, SendInput(text="/agents", enter=True), push=True)
    send(team.worker.id, SendInput(text="hello", enter=True))
    with pytest.raises(InputDisabled):
        send(team.worker.id, SendInput(text="hello again", enter=True), push=True)
    assert typed(team.pane) == ["/agents", "hello"]


def test_nothing_is_typed_onto_a_draft_dimmed_with_its_box(team: Team, auth: dict[str, str]) -> None:
    """Another panel has the focus: the whole box is drawn faint, the owner's draft too."""
    team.pane.screen = "• Done.\n\n\x1b[2m› half a draft\x1b[0m\n\n  status"
    send = team.app.state.directory.send_input
    for text, push in (("my message", False), ("/status", False), ("/status", True)):
        with pytest.raises(BoxTaken):
            send(team.worker.id, SendInput(text=text, enter=True), push=push)
    team.sends("one")
    assert team.typed() == []
    [held] = team.client.get(f"/v1/sessions/{team.worker.id}/tasks", headers=auth).json()
    assert held["held_reason"] == "input_disabled"


def test_try_again_is_the_owners_alone_and_sends_one(team: Team, auth: dict[str, str]) -> None:
    url = f"/v1/sessions/{team.worker.id}/retry"
    post = team.client.post
    assert post(url, headers=auth).status_code == 409  # it did not fail
    team.fails(ErrorKind.LOGIN_REQUIRED)
    assert post(url, headers=auth).json() == {"held": False}
    team.sends("one", "two")
    assert post(url).status_code == 401
    cli = team.app.state.tokens.extra[CLI_TOKEN_NAME]
    assert post(url, headers={"Authorization": f"Bearer {cli}"}).status_code in (403, 409)
    assert post(url, headers={"Authorization": f"Bearer {team.worker_token}"}).status_code in (401, 403)
    assert team.typed() == []
    taps = [threading.Thread(target=post, args=(url,), kwargs={"headers": auth}) for _ in range(4)]
    for tap in taps:
        tap.start()
    for tap in taps:
        tap.join()
    assert team.typed() == ["one"]
    assert post(url, headers=auth).status_code == 200  # still on its way
    assert team.typed() == ["one"]
    team.works()
    assert post(url, headers=auth).status_code == 409


def test_events_it_watches_for_go_in_as_one_message_when_due_and_never_beside_a_task(
    team: Team, auth: dict[str, str]
) -> None:
    watches = team.app.state.watches
    watches._watchers[team.worker.id] = Watcher(events=deque([Told(1, "[e #1] one"), Told(2, "[e #2] two")]))
    team.fails(ErrorKind.LOGIN_REQUIRED)
    sent = lambda: [text for _, text in team.pane.sent if "[e #" in text]  # noqa: E731
    watches.deliver()
    assert sent() == []
    assert team.client.post(f"/v1/sessions/{team.worker.id}/retry", headers=auth).json() == {"held": True}
    watches.deliver()
    assert len(sent()) == 1 and "[e #1] one" in sent()[0] and "[e #2] two" in sent()[0]
    team.sends("a task")
    team.tasks.deliver()  # that was the one: the task waits
    assert not any("a task" in text for text in typed(team.pane))


def test_two_senders_at_once_send_one(db: Database) -> None:
    releases = at(Releases(SqliteTaskRepository(db)), T0 + minutes(10))
    session, went = failing(ErrorKind.CONNECTION), []

    def first() -> bool:
        assert not releases.due(session) and not releases.through(session, lambda: bool(went.append("second")) or True)
        went.append("first")
        return True

    assert not releases.through(session, lambda: False)  # not sent (a draft in its box): still due
    assert releases.through(session, first)
    assert went == ["first"] and not releases.due(session)


def test_a_thread_with_no_pane_gets_a_due_task_whole(tmp_path: Path) -> None:
    server = FakeAppServer()
    client, source, auth = _client(tmp_path, server)
    client.post("/v1/sessions", headers=auth, json={"runtime": "codex", "cwd": str(tmp_path), "headless": True})
    error = {"message": "Slow down.", "codexErrorInfo": "rateLimitExceeded"}
    turn = {"id": "t1", "status": "failed", "error": error, "completedAt": time.time() - 3600}
    source.apply(Message(method="turn/completed", params={"threadId": THREAD, "turn": turn}))
    assert client.get(f"/v1/sessions/{THREAD}", headers=auth).json()["state"] == "error"
    tasks = client.app.state.team_tasks  # type: ignore[attr-defined]
    for text in ("one", "two"):
        tasks.send(None, "phone", THREAD, text)
    tasks.deliver()
    assert len([c for c in server.calls if c[0] == "turn/start"]) == 1


def test_no_agent_has_a_tool_for_it(team: Team) -> None:
    for token in (team.token, team.worker_token):
        tools = _rpc(team.client, token, "tools/list").json()["result"]["tools"]
        assert tools and not [t["name"] for t in tools if "retry" in t["name"] or "try_again" in t["name"]]


def test_a_release_is_kept_as_it_was(db: Database) -> None:
    repo = SqliteTaskRepository(db)
    releases = at(Releases(repo), T0)
    releases.ask(failing(ErrorKind.SUBSCRIPTION))
    [(_, kept)] = repo.releases().items()
    assert kept.asked and kept.due_at is None
    releases.look(lambda _: in_state(S.IDLE))
    assert repo.releases() == {}


# --- its sign-in changed, and what became of a task ---------------------------------------------


class Signed:
    """The login file as its marker says it."""

    def __init__(self) -> None:
        self.at, self.there = 1, True

    def marker(self, record: Any) -> tuple[int, ...]:
        return (self.at,)

    def present(self, record: Any) -> bool:
        return self.there


def looks(team: Team, closed: bool = False) -> bool:
    svc = team.app.state.sessions
    return bool(svc.look_at_sign_in(svc.record(team.worker.id), svc.live_of(team.worker.id), closed))


def test_a_changed_sign_in_lets_one_through_each_time(team: Team) -> None:
    team.app.state.sessions.sign_ins = signed = Signed()
    signed.at = 5  # what it was before the failure says nothing
    team.fails(ErrorKind.LOGIN_REQUIRED)
    team.sends("one", "two", "three")
    assert not looks(team) and team.typed() == []
    signed.at, signed.there = 6, False  # signed out for good: the file changed too
    assert not looks(team) and team.typed() == []
    signed.at, signed.there = 7, True
    assert looks(team) and not looks(team)
    assert team.typed() == ["one"] and team.typed() == ["one"]
    team.fails(ErrorKind.LOGIN_REQUIRED)  # and that turn failed too: from a new look
    assert not looks(team) and team.typed() == ["one"]
    assert looks(team, closed=True)  # its own login dialog closed
    assert team.typed() == ["one", "two"]


def test_a_sign_in_is_known_by_its_file_alone(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".codex").mkdir(parents=True)
    signs = SignIns(Accounts(home, {}, {}))
    record: Any = SimpleNamespace(runtime="codex", account=None, launch_home=None)
    assert signs.marker(record) == () and not signs.present(record)
    login = home / ".codex" / "auth.json"
    login.write_text('{"tokens": {"access_token": "made-up"}}')
    first = signs.marker(record)
    assert first and signs.present(record) and signs.marker(record) == first
    login.write_text('{"tokens": {"access_token": "made-up-2"}}')
    assert signs.marker(record) != first
    assert signs.marker(SimpleNamespace(runtime="opencode", account=None, launch_home=None)) is None  # type: ignore[arg-type]


def lead_tasks(team: Team, auth: dict[str, str]) -> list[str]:
    sent = team.client.get(f"/v1/sessions/{team.worker.id}/tasks", headers=auth, params={"limit": 50}).json()
    lead = next(t["from_id"] for t in sent if t["from_id"])
    told = team.client.get(f"/v1/sessions/{lead}/tasks", headers=auth, params={"limit": 50}).json()
    return [t["text"] for t in told if t["to_id"] == lead]


def prompted(team: Team, text: str) -> None:
    svc = team.app.state.sessions
    svc.live_of(team.worker.id).prompt = prompt_digest(text)


def test_a_sender_is_told_once_that_the_turn_of_its_task_failed(team: Team, auth: dict[str, str]) -> None:
    team.sends("Add retries")
    assert team.typed() == ["Add retries"]
    team.fails(ErrorKind.RATE_LIMITED)  # whose turn it was is not known: nothing is claimed
    team.tasks.deliver()
    assert lead_tasks(team, auth) == []
    prompted(team, "the owner's own words")
    team.fails(ErrorKind.RATE_LIMITED)
    team.tasks.deliver()
    assert lead_tasks(team, auth) == []
    prompted(team, typed(team.pane)[0])
    team.fails(ErrorKind.RATE_LIMITED)
    for _ in range(3):
        team.tasks.deliver()
    [told] = lead_tasks(team, auth)
    assert "reached worker, but its turn failed: it is rate limited. It said: Slow down." in told
    assert team.typed() == ["Add retries"]  # never typed again


def test_an_older_failure_of_the_same_words_is_not_this_tasks(team: Team, auth: dict[str, str]) -> None:
    team.fails(ErrorKind.CONNECTION, ago=10)  # let through at once
    team.sends("Add retries")
    assert team.typed() == ["Add retries"]
    svc = team.app.state.sessions
    live, words = svc.live_of(team.worker.id), typed(team.pane)[0]
    live.failure = replace(live.failure, prompt=prompt_digest(words))  # the same words failed before
    svc.refresh(svc.record(team.worker.id), live, S.ERROR)
    team.tasks.deliver()
    assert lead_tasks(team, auth) == []
    prompted(team, words)
    team.fails(ErrorKind.CONNECTION)
    team.tasks.deliver()
    assert len(lead_tasks(team, auth)) == 1


def test_a_sender_is_told_though_its_teammates_clock_is_behind(team: Team, auth: dict[str, str]) -> None:
    team.sends("Add retries")
    team.typed()
    prompted(team, typed(team.pane)[0])
    team.fails(ErrorKind.RATE_LIMITED, ago=5)  # "before" it was typed, by that machine
    team.tasks.deliver()
    assert len(lead_tasks(team, auth)) == 1
