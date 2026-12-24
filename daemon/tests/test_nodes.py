"""The hub's view of its nodes, without a network: joining, what they report, ids, offline."""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.infra.bus import EventBus
from muxtower.infra.db import Database
from muxtower.nodes.api import NodeApi
from muxtower.nodes.hub import Nodes
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import METHODS, PROTOCOL, Hello
from muxtower.nodes.repository import SqliteNodeRepository
from muxtower.nodes.source import NodeSource
from muxtower.runtimes.models import AgentState, Queue
from muxtower.sessions.folder_paths import FolderPaths
from muxtower.sessions.models import CreateSession, GitPlace
from muxtower.sessions.ports import PaneInputSource, SessionSource
from muxtower.teams.ports import Checkout
from muxtower.terminal.models import SendInput
from tests import screens
from tests.fakes import FakeTmux
from tests.test_notify_text import session


def nodes(tmp_path: Path) -> tuple[Nodes, NodeSource, EventBus]:
    db = Database(tmp_path / "db.sqlite")
    db.migrate()
    bus = EventBus()
    hub = Nodes(SqliteNodeRepository(db), bus)
    return hub, NodeSource(hub), bus


def report(**over: Any) -> dict[str, Any]:
    return session(**over).model_dump(mode="json")


def test_a_node_joins_with_its_own_token_and_can_be_removed(tmp_path: Path) -> None:
    hub, _, _ = nodes(tmp_path)
    name, token = hub.claim("Ada's MacBook")
    again, _ = hub.claim("Ada's MacBook")
    assert (name, again) == ("ada-s-macbook", "ada-s-macbook-2")
    assert hub.authenticate(token) == name and hub.authenticate("mxn_nope") is None
    hub.revoke(name)
    assert hub.authenticate(token) is None
    assert [n.name for n in nodes(tmp_path)[0].infos()] == ["ada-s-macbook-2"]  # kept in SQLite


def test_its_sessions_are_listed_under_hub_ids_and_offline_from_its_last_report(tmp_path: Path) -> None:
    hub, source, _ = nodes(tmp_path)
    name, _ = hub.claim("mac")
    hub.on_event(name, "sessions", [
        report(id="a1", machine="mac", on_host=True, cwd="/disk/shop", folder_cwd="/Users/dev/projects/shop"),
        report(id="cse_1", source=SessionSource.REMOTE_CONTROL, on_host=True),
    ])  # fmt: skip
    views = {v.id: v for v in source.views()}
    assert set(views) == {"mac~a1", "cse_1"}
    assert views["mac~a1"].node == "mac" and views["mac~a1"].machine == "mac"
    assert views["mac~a1"].cwd == "/disk/shop" and views["mac~a1"].folder == "/Users/dev/projects/shop"
    assert views["cse_1"].folder == views["cse_1"].cwd
    assert views["mac~a1"].offline and not views["mac~a1"].capabilities.screen  # never linked yet

    hub.flush()  # kept from a thread of its own, off the event loop
    _, restarted = nodes(tmp_path)[:2]  # the hub restarts: still listed, offline
    assert {v.id for v in restarted.views()} == {"mac~a1", "cse_1"}
    assert restarted.owns("mac~a1") and not restarted.owns("a1")  # a plain id is this daemon's own


def test_a_node_counts_its_archived_sessions_apart(tmp_path: Path) -> None:
    hub, _, _ = nodes(tmp_path)
    name, _ = hub.claim("build-box")
    ended = "2026-01-02T03:04:05+00:00"
    hub.on_event(name, "sessions", [
        report(id="live"),
        report(id="hid", hidden=True),  # hidden: still on the machine, counted with the others
        report(id="cut", interrupted_at=ended),  # interrupted: waits to be started again, not archived
        report(id="old1", archived_at=ended),
        report(id="old2", archived_at=ended, hidden=True),  # archived wins over hidden
    ])  # fmt: skip
    (info,) = hub.infos()
    assert (info.sessions, info.archived) == (3, 2)

    hub.on_event(name, "sessions", [report(id="live")])
    assert (hub.infos()[0].sessions, hub.infos()[0].archived) == (1, 0)


def test_the_hub_only_reads_git_for_its_own_folders(make_app: Callable[..., FastAPI], tmp_path: Path) -> None:
    app = make_app()
    cwd = str(tmp_path)
    local = app.state.sessions.create(CreateSession(runtime="claude", cwd=cwd))
    directory = app.state.directory
    asked: list[str] = []

    def checkout(path: str) -> Checkout:
        asked.append(path)
        return Checkout("shop", "git root", cwd, "hub-branch", cwd)

    directory.checkout = checkout
    node, _ = app.state.nodes.claim("build-box")
    reported = GitPlace(repo=cwd, worktree=cwd, branch="node-branch")
    app.state.nodes.on_event(node, "sessions", [report(id="worker", on_host=True, cwd=cwd, git=reported)])
    assert directory.get(f"{node}~worker").git == reported
    assert asked == []

    assert directory.get(local.id).git.branch == "hub-branch"
    assert asked == [cwd]
    directory.marks.place(local.id, node, cwd)
    assert directory.get(local.id).git is None
    assert asked == [cwd]

    home = tmp_path / "home"
    disk = tmp_path / "disk"
    home.mkdir()
    disk.mkdir()
    (home / "projects").symlink_to(disk, target_is_directory=True)
    directory.folder_paths = FolderPaths(str(home))
    reported = GitPlace(repo=str(disk), worktree=str(disk), branch="node-branch")
    app.state.nodes.on_event(node, "sessions", [report(id="worker", on_host=True, cwd=str(disk), git=reported)])
    directory.marks.place(f"{node}~worker", directory.hub_name, str(disk))
    assert directory.get(f"{node}~worker").git == reported
    listed = next(s for s in directory.list() if s.id == f"{node}~worker")
    assert listed.git == reported and listed.folder_cwd is None
    assert asked == [cwd]


def test_a_remote_control_session_is_listed_from_where_its_agent_runs(tmp_path: Path) -> None:
    hub, source, _ = nodes(tmp_path)
    name, _ = hub.claim("mac")
    source.elsewhere = lambda sid: sid == "cse_1"  # this daemon's own Remote Control lists it too
    hub.on_event(name, "sessions", [report(id="cse_1", source=SessionSource.REMOTE_CONTROL, on_host=False)])
    assert not source.owns("cse_1") and source.views() == []  # it runs elsewhere: the source here keeps it
    hub.on_event(name, "sessions", [report(id="cse_1", source=SessionSource.REMOTE_CONTROL, on_host=True)])
    assert source.owns("cse_1") and [v.id for v in source.views()] == ["cse_1"]  # it runs on the node


def test_attention_is_announced_when_a_session_starts_needing_the_owner(tmp_path: Path) -> None:
    hub, _, bus = nodes(tmp_path)
    name, _ = hub.claim("mac")
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    bus.subscribe("attention:*", queue)
    hub.on_event(name, "sessions", [report(id="a1", state=AgentState.NEEDS_PERMISSION, needs_attention=True)])
    assert queue.empty()  # first sight: not announced
    hub.on_event(name, "sessions", [report(id="a1", state=AgentState.IDLE)])
    hub.on_event(name, "sessions", [report(id="a1", state=AgentState.NEEDS_PERMISSION, needs_attention=True)])
    assert queue.get_nowait()[0] == "attention:mac~a1" and queue.empty()


def test_a_link_answers_requests_and_fails_them_when_it_drops(tmp_path: Path) -> None:
    hub, _, _ = nodes(tmp_path)
    name, _ = hub.claim("mac")
    sent: list[str] = []

    async def run() -> None:
        async def send(frame: str) -> None:
            sent.append(frame)

        async def hangup(code: int) -> None:
            pass

        link = NodeLink(name, send, hangup)
        await hub.attach(name, link, Hello(protocol=PROTOCOL, name="mac", version="1", home_folder="/Users/dev"))
        info = hub.infos()[0]
        assert info.online and info.home_folder == "/Users/dev"
        call = asyncio.create_task(link.call("deny", {"session_id": "a1"}, timeout=5))
        await asyncio.sleep(0)
        link.answered({"id": 1, "error": {"status": 409, "message": "nothing is waiting"}})
        try:
            await call
            raise AssertionError("expected the node's 409")
        except Exception as exc:  # noqa: BLE001
            assert type(exc).__name__ == "Conflict" and str(exc) == "nothing is waiting"
        pending = asyncio.create_task(link.call("deny", {"session_id": "a1"}, timeout=5))
        await asyncio.sleep(0)
        hub.detach(name, link)
        try:
            await pending
            raise AssertionError("expected a dropped link to fail the call")
        except Exception as exc:  # noqa: BLE001
            assert type(exc).__name__ == "Unavailable"
        assert not hub.infos()[0].online and hub.infos()[0].last_seen is not None

    asyncio.run(run())
    assert '"method": "deny"' in sent[0]


def test_a_queued_message_is_sent_now_where_its_session_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub, source, _ = nodes(tmp_path)
    name, _ = hub.claim("mac")
    hub.on_event(name, "sessions", [report(id="a1", queue=Queue.READY)])
    assert source.get("mac~a1").queue is Queue.NONE  # its machine is away
    asked: list[tuple[str, str]] = []
    monkeypatch.setattr(source, "_call", lambda sid, method, *_: asked.append((sid, method)))
    assert isinstance(source, PaneInputSource)  # how the directory knows
    source.send_now("mac~a1")
    assert asked == [("mac~a1", "send_now")] and "send_now" in METHODS


def test_explicit_create_requires_advertised_account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from muxtower.agents.account_models import AccountInfo
    from muxtower.errors import Conflict

    hub, source, _ = nodes(tmp_path)
    name, _ = hub.claim("build-box")

    async def send(_: str) -> None:
        raise AssertionError("the request should be handled in the fake call")

    async def hangup(_: int) -> None:
        return None

    link = NodeLink(name, send, hangup)
    monkeypatch.setattr(hub, "link_of", lambda _: link)
    monkeypatch.setattr(source, "_call_link", lambda *_: report(id="worker", account_id="work"))
    request = CreateSession(runtime="codex", account_id="work")
    with pytest.raises(Conflict, match="did not advertise"):
        source.create(name, request)
    link.accounts = [AccountInfo(id="work", runtime="codex", label="work")]
    assert source.create(name, request).account_id == "work"


def test_default_resume_uses_runtime_flags_on_an_older_node(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from muxtower.runtimes.spec import builtin_spec

    hub, source, _ = nodes(tmp_path)
    source.resume_flags = lambda runtime: builtin_spec(runtime).resume
    name, _ = hub.claim("build-box")

    async def send(_: str) -> None:
        raise AssertionError("the request should be handled in the fake call")

    async def hangup(_: int) -> None:
        return None

    link = NodeLink(name, send, hangup)
    monkeypatch.setattr(hub, "link_of", lambda _: link)
    sent = []

    def call(_link: NodeLink, method: str, params: dict[str, Any], _timeout: float) -> dict[str, Any]:
        sent.append((method, params["request"]))
        return report(id="worker")

    monkeypatch.setattr(source, "_call_link", call)
    source.create(name, CreateSession(runtime="codex", resume="thread", args=["--model", "example"]))
    method, request = sent[0]
    assert method == "create"
    assert request["args"] == ["--model", "example", "resume", "thread"]
    assert "resume" not in request and "account_id" not in request and "create_cwd" not in request


def test_node_create_omits_default_create_cwd_and_forwards_true(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from muxtower.errors import Conflict, ConflictCode
    from muxtower.nodes.protocol import error_of, failure

    hub, source, _ = nodes(tmp_path)
    name, _ = hub.claim("build-box")
    sent: list[dict[str, Any]] = []

    def call(_name: str, method: str, params: dict[str, Any], _timeout: float) -> dict[str, Any]:
        assert method == "create"
        sent.append(params["request"])
        return report(id="worker")

    async def unused(_: Any) -> None:
        raise AssertionError("the fake call handles this request")

    link = NodeLink(name, unused, unused)
    monkeypatch.setattr(hub, "link_of", lambda _: link)
    monkeypatch.setattr(source, "_call_link", call)
    source.create(name, CreateSession(runtime="claude-code", cwd="/srv/new"))
    source.create(name, CreateSession(runtime="claude-code", cwd="/srv/new", create_cwd=True))
    assert "create_cwd" not in sent[0]
    assert sent[1]["create_cwd"] is True

    # Missing-directory conflict code round-trips over the hub/node protocol.
    frame = json.loads(failure(7, Conflict("directory does not exist: /srv/new", code=ConflictCode.DIRECTORY_MISSING)))
    err = frame["error"]
    decoded = error_of(err["status"], err["message"], err.get("data"))
    assert isinstance(decoded, Conflict) and decoded.response.code == ConflictCode.DIRECTORY_MISSING


def test_owner_input_uses_the_nodes_live_dialog(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    node = make_app(state_dir=tmp_path / "node")
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.IDLE
    node.state.monitor.tick()
    api = NodeApi(node.state.directory, None, None, None, node.state.audit, None)  # type: ignore[arg-type]
    [reported] = api.sessions()
    sid = reported["id"]
    app = make_app(state_dir=tmp_path / "hub")
    hub = app.state.nodes
    name, _ = hub.claim("build-box")
    hub.on_event(name, "sessions", [reported])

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
        pane.screen = screens.LOGIN_CODE
        directory = app.state.directory
        assert not await asyncio.to_thread(
            directory.send_or_hold, remote_id, SendInput(text="example-code", enter=True)
        )
        assert pane.sent == [("text", "example-code"), ("key", "Enter")]
        assert node.state.directory.held(sid) == 0
        node.state.monitor.tick()
        hub.on_event(name, "sessions", api.sessions())
        pending = directory.get(remote_id).pending
        assert pending and pending.login and pending.takes_text
        task = SendInput(text="review the change", enter=True)
        assert not await asyncio.to_thread(directory.send_if_no_dialog, remote_id, task)
        pane.screen = screens.IDLE
        node.state.monitor.tick()
        assert await asyncio.to_thread(directory.send_if_no_dialog, remote_id, task)
        assert pane.sent[-2:] == [("text", "review the change"), ("key", "Enter")]

    asyncio.run(run())


def test_protocol_two_node_gets_teammate_tasks_when_idle(make_app: Callable[..., FastAPI], tmux: FakeTmux) -> None:
    app = make_app()
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.IDLE
    app.state.monitor.tick()
    [idle] = app.state.directory.list()
    hub = app.state.nodes
    name, _ = hub.claim("build-box")
    remote_id = f"{name}~{idle.id}"
    delivered: list[str] = []

    async def run() -> None:
        async def send(frame: str) -> None:
            request = json.loads(frame)
            assert request["method"] == "input"
            assert request["params"]["session_id"] == idle.id
            delivered.append(request["params"]["body"]["text"])
            link.answered({"id": request["id"], "result": None})

        async def hangup(_: int) -> None:
            pass

        link = NodeLink(name, send, hangup)
        hub.take(name, link, Hello(protocol=2, oldest=1, name=name, version="1"))
        assert link.protocol_version == 2

        def report_state(state: AgentState, needs_attention: bool) -> None:
            hub.on_event(
                name,
                "sessions",
                [idle.model_copy(update={"state": state, "needs_attention": needs_attention}).model_dump(mode="json")],
            )

        tasks = app.state.team_tasks
        report_state(AgentState.NEEDS_ANSWER, False)  # the dialog state also guards input on its own
        await asyncio.to_thread(tasks.send, None, "phone", remote_id, "review the change", wait=False)
        await asyncio.to_thread(tasks.deliver)
        assert delivered == [] and len(tasks.repo.held()) == 1

        report_state(AgentState.IDLE, True)
        await asyncio.to_thread(tasks.deliver)
        assert delivered == [] and len(tasks.repo.held()) == 1

        report_state(AgentState.IDLE, False)
        await asyncio.to_thread(tasks.deliver)
        assert len(delivered) == 1 and delivered[0].endswith("review the change")
        assert not tasks.repo.held()

    asyncio.run(run())


def test_a_nodes_conversation_news_reach_the_hub_with_their_thread(tmp_path: Path) -> None:
    hub, source, bus = nodes(tmp_path)
    name, _ = hub.claim("build-box")
    hub.on_event(name, "sessions", [report(id="a1")])
    [view] = source.views()
    heard: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    bus.subscribe("conversation:*", heard)
    item = {"seq": 32, "kind": "prompt", "text": "/clear"}
    hub.on_event(name, "conversation", {"session_id": "a1", "items": [item], "thread": "t2"})
    hub.on_event(name, "conversation", {"session_id": "a1", "items": [item]})  # an older node tells none
    topic, news = heard.get_nowait()
    assert topic == f"conversation:{view.id}" and news.thread == "t2" and news.items[0].text == "/clear"
    assert heard.get_nowait()[1].thread is None


@pytest.mark.parametrize("known_at_once", [True, False])
def test_a_conversation_watched_is_read_again_when_its_node_links_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, known_at_once: bool
) -> None:
    """What the node told while the link was down never came, and one that restarted follows nothing."""
    monkeypatch.setattr("muxtower.nodes.hub.CATCH_UP_SECONDS", (0.0, 0.01))
    hub, source, bus = nodes(tmp_path)
    name, _ = hub.claim("mac")
    hub.on_event(name, "sessions", [report(id="a1"), report(id="a2")])
    heard: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    bus.subscribe("conversation:mac~a1", heard)
    asked: list[dict[str, Any]] = []
    said = {
        "session_id": "a1",
        "items": [{"seq": 32, "kind": "reply", "text": "done"}],
        "latest_seq": 32,
        "thread": "t",
    }

    async def run() -> None:
        async def send(frame: str) -> None:
            request = json.loads(frame)
            if request.get("method") != "conversation":
                return
            asked.append(request["params"])
            missing = {"status": 404, "message": "no such session"}  # just restarted: not found yet
            answer = {"result": said} if known_at_once or len(asked) > 1 else {"error": missing}
            asyncio.get_running_loop().call_soon(link.answered, {"id": request["id"], **answer})

        async def hangup(code: int) -> None:
            pass

        link = NodeLink(name, send, hangup)
        await hub.attach(name, link, Hello(protocol=PROTOCOL, name="mac", version="1"))

    asyncio.run(run())
    assert [p["session_id"] for p in asked] == ["a1"] * (1 if known_at_once else 2)  # only the one watched
    topic, news = heard.get_nowait()
    assert topic == "conversation:mac~a1" and news.thread == "t" and news.items[0].text == "done"
    assert heard.empty()


def test_a_session_resumed_on_its_node_is_listed_live_before_the_node_reports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    hub, source, _ = nodes(tmp_path)
    name, _ = hub.claim("mac")
    hub.on_event(name, "sessions", [report(id="a1", machine="mac", archived_at=datetime.now(UTC).isoformat())])
    assert source.get("mac~a1").archived_at is not None
    monkeypatch.setattr(source, "call", lambda *_: report(id="a1", machine="mac"))
    source.resume_archived(name, "a1", None)
    assert source.get("mac~a1").archived_at is None  # a task to it now goes, not undeliverable


def test_session_goal_and_timer_follow_node_reports(tmp_path: Path) -> None:
    hub, source, _ = nodes(tmp_path)
    name, _ = hub.claim("build-box")
    timer = "[10:05:45] 16m timer running"
    hub.on_event(name, "sessions", [report(id="live", goal="检查“构建”", background_tasks=[timer])])
    (current,) = source.views()
    assert current.goal == "检查“构建”" and current.background_tasks == [timer]
    legacy = report(id="live")
    legacy.pop("goal", None)
    legacy.pop("background_tasks", None)
    hub.on_event(name, "sessions", [legacy])
    (updated,) = source.views()
    assert updated.goal is None and updated.background_tasks == []
