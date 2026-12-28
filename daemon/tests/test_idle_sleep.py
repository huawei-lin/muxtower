from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.recovery.idle import empty_prompt
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.models import CreateSession, Session
from muxtower.teams.ports import Task
from muxtower.terminal.models import SendInput
from muxtower.terminal.stream import SessionsFrame
from tests.fakes import FakeTmux
from tests.screens import AGY_BUSY, AGY_READY, CODEX_IDLE, IDLE_BOX, OPENCODE_IDLE
from tests.test_recovery import AGENT


def test_check_the_editor_not_just_the_hook() -> None:
    runtimes = load_runtimes(None)
    agent = runtimes["antigravity"]
    assert empty_prompt(agent, AGY_READY, (2, 0))
    history = "previous output\tcolumn\n"
    assert empty_prompt(agent, history + AGY_READY + " status\tinfo", (2, 1))
    assert not empty_prompt(agent, history + AGY_READY.replace(">", "> \t"), (2, 1))
    hint = "\x1b[94m>\x1b[39m \x1b[90mAuto mode: edits & safe commands auto-approved (shift+tab to cycle)\x1b[39m"
    assert empty_prompt(agent, AGY_READY.replace(">", hint), (2, 0))
    assert not empty_prompt(agent, AGY_BUSY, (2, 1))
    assert not empty_prompt(agent, AGY_READY + "\n> draft", (5, 3))
    assert empty_prompt(runtimes["claude-code"], IDLE_BOX, None)
    codex = CODEX_IDLE.replace("Ask Codex to do anything", "")
    assert empty_prompt(runtimes["codex"], codex, (2, 0))
    editor = OPENCODE_IDLE[: OPENCODE_IDLE.index("  ┃  Build")].count("\n") - 2
    assert empty_prompt(runtimes["opencode"], OPENCODE_IDLE, (4, editor))
    for draft in (
        '"draft";',
        "/model",
        "“中文” µ∆√…· 👩‍💻",
        "a" * 2100,
        "one\ntwo",
        "\t\r\ntext",
        "\x1b[200~hi\x1b[201~",
    ):
        assert not empty_prompt(runtimes["codex"], codex.replace("› ", "› " + draft), (2, 0))
        edited = OPENCODE_IDLE.replace("  ┃\n  ┃\n", "  ┃\n  ┃  " + draft + "\n")
        assert not empty_prompt(runtimes["opencode"], edited, (4, editor))
        assert not empty_prompt(agent, AGY_READY.replace(">", "> " + draft), (2, 0))
        assert not empty_prompt(runtimes["claude-code"], IDLE_BOX.replace("❯ ", "❯ " + draft), None)


def test_sleep_survives_restart_and_only_a_message_resumes(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    def make() -> FastAPI:
        app = make_app(sessions={"sleep_after_hours": 24}, recovery={"mode": "auto"})
        monkeypatch.setattr(app.state.directory, "interrupted_transcript", lambda sid: str(tmp_path / "trace"))
        return app

    app = make()
    service = app.state.sessions
    made = service.create(CreateSession(runtime="claude-code", cwd=str(tmp_path)))
    sid = made.id
    rec = service.record(sid)
    pane = tmux.pane(rec.pane)
    pane.screen = IDLE_BOX
    app.state.monitor.tick()
    rec = service.record(sid)
    rec.agent_id = AGENT
    service.repo.upsert(rec)
    idle = app.state.idle_sessions
    now = datetime.now(UTC)
    assert not idle.sleep(sid, now + timedelta(hours=23))
    later = now + timedelta(hours=25)
    pane.screen = IDLE_BOX.replace("❯ ", "❯ 未发送")
    assert not idle.sleep(sid, later)
    pane.screen = IDLE_BOX
    with app.state.directory.input_lock(sid):
        assert not idle.sleep(sid, later)
    assert idle.sleep(sid, later)
    assert not tmux.panes
    app = make()
    assert app.state.recovery.check() == 0 and not tmux.panes
    listed = app.state.directory.get(sid)
    assert listed.sleeping and not listed.archived_at and listed.capabilities.conversation
    assert not app.state.recovery.interrupted()
    client = TestClient(app)
    _, token = app.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {token}"}
    assert client.get("/v1/recovery", headers=auth).json()["sessions"] == []
    # Older tabs build their restart banner from interrupted_at alone on list and stream updates.
    (row,) = client.get("/v1/sessions", headers=auth).json()
    assert row["sleeping"] and row["interrupted_at"] is None and row["listing"] == "listed"
    old_report = dict(row, interrupted_at=now.isoformat())
    sleeping = Session.model_validate(old_report)
    interrupted = Session.model_validate(dict(old_report, id="actually-interrupted", sleeping=False))
    frame = SessionsFrame(sessions=[sleeping] * 70 + [interrupted]).model_dump(mode="json")
    assert [s["id"] for s in frame["sessions"] if s["interrupted_at"]] == ["actually-interrupted"]
    assert app.state.sessions.record(sid).interrupted_at is not None
    url = f"/v1/sessions/{sid}/input"
    assert client.post(url, headers=auth, json={"key": "Enter"}).status_code == 409
    assert not tmux.panes
    with monkeypatch.context() as missing:
        missing.setattr(app.state.directory, "interrupted_transcript", lambda sid: None)
        failed = client.post(url, headers=auth, json={"text": "keep this", "enter": True})
        assert failed.status_code == 409 and not tmux.panes
        assert app.state.sessions.record(sid).sleeping
    start = tmux.new_session

    def start_ready(*args: object, **kwargs: object):
        ref = start(*args, **kwargs)
        tmux.pane(ref).screen = IDLE_BOX
        return ref

    monkeypatch.setattr(tmux, "new_session", start_ready)
    res = client.post(url, headers=auth, json={"text": "hello", "enter": True})
    assert res.status_code == 204, res.text
    new = app.state.sessions.record(sid)
    assert not new.sleeping and not new.interrupted_at and new.agent_id == AGENT
    assert tmux.pane(new.pane).sent == [("text", "hello"), ("key", "Enter")]


@pytest.mark.parametrize(("way", "answer"), [("send_or_hold", False), ("send_if_no_dialog", True)])
def test_node_sleeps_locally_and_only_its_hub_message_wakes_it(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch,
    way: str, answer: bool,
) -> None:  # fmt: skip
    """The owner's (`send_or_hold`: not held) and a teammate's (`send_if_no_dialog`: sent)."""
    import asyncio
    import json

    from muxtower.nodes.api import NodeApi
    from muxtower.nodes.link import NodeLink
    from muxtower.nodes.protocol import PROTOCOL, Hello
    from muxtower.nodes.source import CREATE_SECONDS

    node = make_app(state_dir=tmp_path / "node", sessions={"sleep_after_hours": 24})
    owner = make_app(state_dir=tmp_path / "hub")
    service = node.state.sessions
    sid = service.create(CreateSession(runtime="claude-code", cwd=str(tmp_path))).id
    record = service.record(sid)
    record.agent_id = AGENT
    service.repo.upsert(record)
    tmux.pane(record.pane).screen = IDLE_BOX
    node.state.monitor.tick()
    monkeypatch.setattr(node.state.directory, "interrupted_transcript", lambda sid: str(tmp_path / "trace"))
    until = datetime.now(UTC) + timedelta(days=2)
    node.state.monitor.add_viewer(sid, 0)
    assert not node.state.idle_sessions.sleep(sid, until)
    node.state.monitor.remove_viewer(sid, 0)
    assert node.state.idle_sessions.sleep(sid, until)
    api = NodeApi(node.state.directory, None, None, None, node.state.audit, None)  # type: ignore[arg-type]
    hub = owner.state.nodes
    name, _ = hub.claim("worker")
    hub.on_event(name, "sessions", api.sessions())
    start = tmux.new_session

    def start_ready(*args: object, **kwargs: object):
        ref = start(*args, **kwargs)
        tmux.pane(ref).screen = IDLE_BOX
        return ref

    monkeypatch.setattr(tmux, "new_session", start_ready)

    async def run() -> None:
        async def send(frame: str) -> None:
            request = json.loads(frame)
            result = await asyncio.to_thread(api.handle, request["method"], request["params"])
            link.answered({"id": request["id"], "result": result})

        async def hangup(_: int) -> None:
            pass

        link = NodeLink(name, send, hangup)
        hub.take(name, link, Hello(protocol=PROTOCOL, oldest=1, name=name, version="1"))
        remote_id = f"{name}~{sid}"
        directory = owner.state.directory
        assert directory.get(remote_id).sleeping and not tmux.panes
        assert directory.get(remote_id).interrupted_at is None
        waits: list[float] = []
        call = directory.nodes._call_link

        def timed(link: NodeLink, method: str, params: dict[str, object], timeout: float) -> object:
            waits.append(timeout)
            return call(link, method, params, timeout)

        monkeypatch.setattr(directory.nodes, "_call_link", timed)
        body = SendInput(text="from hub", enter=True)
        assert await asyncio.to_thread(getattr(directory, way), remote_id, body) is answer
        assert waits == [CREATE_SECONDS]  # as long as starting it may take: given up on sooner, it would go twice
        assert tmux.pane(service.record(sid).pane).sent == [("text", "from hub"), ("key", "Enter")]
        hub.on_event(name, "sessions", api.sessions())
        assert not directory.get(remote_id).sleeping

    asyncio.run(run())


def asleep(app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runtime: str, screen: str,
           cursor: tuple[int, int] | None) -> str:  # fmt: skip
    """A session of `runtime` put to sleep, which shows `screen` once started again."""
    monkeypatch.setattr(app.state.directory, "interrupted_transcript", lambda sid: str(tmp_path / "trace"))
    monkeypatch.setattr(tmux, "capture_box", lambda pane: (tmux.pane(pane).screen, cursor))
    service = app.state.sessions
    sid = service.create(CreateSession(runtime=runtime, cwd=str(tmp_path), name="worker")).id
    record = service.record(sid)
    record.agent_id = AGENT
    service.repo.upsert(record)
    tmux.pane(record.pane).screen = screen
    app.state.monitor.tick()
    assert app.state.idle_sessions.sleep(sid, datetime.now(UTC) + timedelta(hours=25))
    assert app.state.directory.get(sid).sleeping
    return str(sid)


def started_with(tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, screen: str) -> None:
    start = tmux.new_session

    def ready(*args: object, **kwargs: object):
        ref = start(*args, **kwargs)  # type: ignore[arg-type]
        tmux.pane(ref).screen = screen
        return ref

    monkeypatch.setattr(tmux, "new_session", ready)


def words(tmux: FakeTmux, app: FastAPI, sid: str) -> list[str]:
    return [text for kind, text in tmux.pane(app.state.sessions.record(sid).pane).sent if kind in ("text", "paste")]


CODEX_EMPTY = CODEX_IDLE.replace("Ask Codex to do anything", "")
EDITOR = OPENCODE_IDLE[: OPENCODE_IDLE.index("  ┃  Build")].count("\n") - 2
TEAMMATE_TEXT = "“复查” µ∆√…· 👩‍💻 the export; then report"


@pytest.mark.parametrize(
    ("runtime", "screen", "cursor"),
    [
        ("claude-code", IDLE_BOX, None),
        ("codex", CODEX_EMPTY, (2, 0)),
        ("antigravity", AGY_READY, (2, 0)),
        ("opencode", OPENCODE_IDLE, (4, EDITOR)),
    ],
)
def test_a_teammates_task_wakes_a_sleeping_session(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch,
    runtime: str, screen: str, cursor: tuple[int, int] | None,
) -> None:  # fmt: skip
    app = make_app(sessions={"sleep_after_hours": 24})
    sid = asleep(app, tmux, tmp_path, monkeypatch, runtime, screen, cursor)
    started_with(tmux, monkeypatch, screen)
    tasks = app.state.team_tasks
    for text in (TEAMMATE_TEXT, "and the second"):  # in order, both into the one session started again
        tasks.send(None, "phone", sid, text, wait=False)
    tasks.deliver()
    assert not app.state.sessions.record(sid).sleeping
    assert [t.status for t in tasks.recent([sid])[sid]] == ["delivered", "delivered"]
    sent = words(tmux, app, sid)
    assert len(sent) == 2 and sent[0].endswith(TEAMMATE_TEXT) and sent[1].endswith("and the second")
    assert len(tmux.panes) == 1


def test_a_session_slow_to_wake_gets_the_task_once_when_it_is_ready(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Started, but not at its prompt in time: nothing is typed into it while it loads, and nothing twice."""
    app = make_app(sessions={"sleep_after_hours": 24})
    sid = asleep(app, tmux, tmp_path, monkeypatch, "claude-code", IDLE_BOX, None)
    started_with(tmux, monkeypatch, "Loading…")
    monkeypatch.setattr("muxtower.recovery.idle.WAKE_SECONDS", 0.0)
    tasks = app.state.team_tasks
    tasks.send(None, "phone", sid, "check it", wait=False)
    for _ in range(3):
        tasks.deliver()
    assert words(tmux, app, sid) == [] and len(tmux.panes) == 1  # started once
    assert [t.status for t in tasks.recent([sid])[sid]] == ["held"]
    tmux.pane(app.state.sessions.record(sid).pane).screen = IDLE_BOX
    app.state.monitor.tick()
    for _ in range(2):
        tasks.clock = lambda: 1e12  # waited for long enough, if it was never seen idle
        tasks.deliver()
    assert len(words(tmux, app, sid)) == 1
    assert [t.status for t in tasks.recent([sid])[sid]] == ["delivered"]


def queued(app: FastAPI, sid: str, text: str, hours: float) -> None:
    """A task to `sid` that has waited `hours` already (its machine was offline, or an update came)."""
    at = datetime.now(UTC) - timedelta(hours=hours)
    app.state.team_tasks.repo.add(Task(0, at, None, "phone", sid, text, "held"))


@pytest.mark.parametrize(
    ("runtime", "screen", "cursor"),
    [
        ("claude-code", IDLE_BOX, None),
        ("codex", CODEX_EMPTY, (2, 0)),
        ("antigravity", AGY_READY, (2, 0)),
        ("opencode", OPENCODE_IDLE, (4, EDITOR)),
    ],
)
def test_a_task_left_waiting_for_days_wakes_no_one_until_something_new_does(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch,
    runtime: str, screen: str, cursor: tuple[int, int] | None,
) -> None:  # fmt: skip
    """An update, or a machine back online, never brings old sessions back for what was sent long ago."""
    app = make_app(sessions={"sleep_after_hours": 24})
    sid = asleep(app, tmux, tmp_path, monkeypatch, runtime, screen, cursor)
    started_with(tmux, monkeypatch, screen)
    tasks = app.state.team_tasks
    queued(app, sid, "old news", 25)
    for _ in range(3):
        tasks.deliver()
    assert app.state.sessions.record(sid).sleeping and not tmux.panes
    assert [t.status for t in tasks.recent([sid])[sid]] == ["held"]  # kept, not dropped
    tasks.send(None, "phone", sid, "new work", wait=False)
    tasks.deliver()
    sent = words(tmux, app, sid)
    assert len(sent) == 2 and sent[0].endswith("old news") and sent[1].endswith("new work")


def test_a_task_left_waiting_for_days_goes_once_the_owner_wakes_its_session(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make_app(sessions={"sleep_after_hours": 24})
    sid = asleep(app, tmux, tmp_path, monkeypatch, "claude-code", IDLE_BOX, None)
    started_with(tmux, monkeypatch, IDLE_BOX)
    queued(app, sid, "old news", 25)
    app.state.team_tasks.deliver()
    assert not tmux.panes
    app.state.directory.send_or_hold(sid, SendInput(text="hello", enter=True))
    app.state.team_tasks.deliver()
    sent = words(tmux, app, sid)
    assert sent[0] == "hello" and len(sent) == 2 and sent[1].endswith("old news")


def test_a_task_that_waited_less_than_a_day_still_wakes_its_session(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A laptop closed overnight: the work sent to it meanwhile is still wanted."""
    app = make_app(sessions={"sleep_after_hours": 24})
    sid = asleep(app, tmux, tmp_path, monkeypatch, "claude-code", IDLE_BOX, None)
    started_with(tmux, monkeypatch, IDLE_BOX)
    queued(app, sid, "last night's", 23)
    app.state.team_tasks.deliver()
    assert len(words(tmux, app, sid)) == 1


def test_a_task_never_starts_a_session_whose_conversation_is_gone(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make_app(sessions={"sleep_after_hours": 24})
    sid = asleep(app, tmux, tmp_path, monkeypatch, "claude-code", IDLE_BOX, None)
    monkeypatch.setattr(app.state.directory, "interrupted_transcript", lambda sid: None)
    tasks = app.state.team_tasks
    tasks.send(None, "phone", sid, "check it", wait=False)
    tasks.deliver()
    assert app.state.sessions.record(sid).sleeping and not tmux.panes
    assert [t.status for t in tasks.recent([sid])[sid]] == ["held"]


def test_an_agents_direct_message_wakes_a_sleeping_session(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_teams import _tool

    app = make_app(sessions={"sleep_after_hours": 24})
    sid = asleep(app, tmux, tmp_path, monkeypatch, "claude-code", IDLE_BOX, None)
    started_with(tmux, monkeypatch, IDLE_BOX)
    lead = app.state.sessions.create(CreateSession(runtime="claude-code", cwd=str(tmp_path), name="lead"))
    token = str(tmux.pane(app.state.sessions.record(lead.id).pane).env["MUXTOWER_MCP_TOKEN"])
    said = _tool(TestClient(app), token, "send_message", session_id=sid, text="are you there?")
    assert said.startswith("Typed into worker directly")
    (sent,) = words(tmux, app, sid)
    assert sent.startswith("[muxtower message from") and sent.endswith("are you there?")
