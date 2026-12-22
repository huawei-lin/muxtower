"""What the session list keeps between two listings: whether an archived session can be started again, how its
folders are spelled, and the list itself, for the hub's own looks after a change. None may outlive what it says."""

import asyncio
import os
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.infra.bus import EventBus
from muxtower.infra.db import Database
from muxtower.recovery import resumable
from muxtower.sessions.directory import SHARED_SECONDS
from muxtower.sessions.models import CreateSession, UpdateSession
from muxtower.sessions.repository import SqliteSessionRepository
from muxtower.sources.opencode import archive
from muxtower.teams import placing
from tests.fakes import FakeTmux
from tests.test_linked_archive import _up, linked_app, make_db, server  # noqa: F401 - fixtures
from tests.test_resume_archived import AGENT, _archived, _transcript, claude  # noqa: F401 - fixtures


def _settled(*paths: Path) -> None:
    """Written an hour ago: not so lately that what is read of it is never kept."""
    old = time.time_ns() - 3600 * 10**9
    for path in paths:
        if path.exists():
            os.utime(path, ns=(old, old))


def _why(app: FastAPI, session_id: str) -> str | None:
    found = next(s for s in app.state.directory.list() if s.id == session_id)
    return found.resume_blocked.code if found.resume_blocked else None


def test_an_archived_session_whose_transcript_goes_says_so_on_the_next_list(
    make_app: Callable[..., FastAPI],
    tmp_path: Path,
    claude: Path,  # noqa: F811
) -> None:
    app = make_app()
    path = _transcript(claude, AGENT)
    _settled(path, path.parent, path.parent.parent, claude / "sessions")
    sid, other = _archived(app, tmp_path), _archived(app, tmp_path, "claude", None)
    assert (_why(app, sid), _why(app, other)) == (None, "transcript")
    path.unlink()
    assert _why(app, sid) == "transcript"
    assert app.state.recovery.resumable(*_kept(app, sid)).code == "transcript"


def _kept(app: FastAPI, sid: str) -> tuple[Any, Any]:
    store = app.state.archiver.archive_store
    return store.record(sid), store.get(sid)


def test_a_remote_id_noted_later_finds_an_old_record_s_conversation(
    make_app: Callable[..., FastAPI],
    tmp_path: Path,
    claude: Path,  # noqa: F811
) -> None:
    app = make_app()
    path = _transcript(claude, AGENT)
    bridge = claude / "sessions" / "4000001.json"
    bridge.write_text(f'{{"pid": 4000001, "sessionId": "{AGENT}", "cwd": "/w", "bridgeSessionId": "session_x"}}')
    _settled(path, path.parent, path.parent.parent, bridge, bridge.parent)
    sid = _archived(app, tmp_path, "claude", None)
    _archived(app, tmp_path, "claude", None)
    assert _why(app, sid) == "transcript"
    app.state.sessions.repo.note_remote_ids(sid, ["cse_x"])
    assert _why(app, sid) is None


def test_what_changes_no_file_s_stamp_is_seen_within_the_bound_and_at_once_by_a_start(
    make_app: Callable[..., FastAPI],
    tmp_path: Path,
    claude: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = make_app()
    path = _transcript(claude, AGENT)
    _settled(path, path.parent, path.parent.parent, claude / "sessions")
    sid = _archived(app, tmp_path)
    _archived(app, tmp_path)
    assert _why(app, sid) is None
    found = app.state.recovery.resumability
    monkeypatch.setattr(found.processes, "transcript_for", lambda _agent: None, raising=False)
    assert _why(app, sid) is None  # nothing says it changed
    assert app.state.recovery.resumable(*_kept(app, sid)).code == "transcript"  # a start looks now
    real = time.monotonic
    monkeypatch.setattr(resumable.time, "monotonic", lambda: real() + resumable.FOUND_SECONDS)
    assert _why(app, sid) == "transcript"
    assert resumable.FOUND_SECONDS <= 30


def test_a_store_is_opened_again_once_its_database_or_its_log_changed(
    linked_app: FastAPI,  # noqa: F811
    tmux: FakeTmux,
    tmp_path: Path,
    server: Any,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tests.test_linked_archive import created

    data = tmp_path / "data"
    (data / "opencode").mkdir(parents=True)
    path = make_db(data / "opencode" / "opencode.db")
    wal = Path(f"{path}-wal")
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    sid, _ = _up(linked_app, tmux, tmp_path, created("ses_a"))
    linked_app.state.archiver.archive(sid)
    opened: list[str] = []
    real = archive.has_session
    monkeypatch.setattr(archive, "has_session", lambda db, s: opened.append(s) or real(db, s))

    _why(linked_app, sid)  # reading a cleanly closed database may make its empty log
    _settled(path, wal)
    assert _why(linked_app, sid) is None
    opened.clear()
    assert _why(linked_app, sid) is None and opened == []  # the same store: not opened
    assert linked_app.state.recovery.resumable(*_kept(linked_app, sid)) is None
    assert opened == ["ses_a"]  # a start asks it, whatever is kept

    live = sqlite3.connect(path)  # an OpenCode at work: its delete is in the log alone
    try:
        live.execute("PRAGMA journal_mode = WAL")
        live.execute("PRAGMA wal_autocheckpoint = 0")
        live.commit()
        _settled(path, wal)
        assert _why(linked_app, sid) is None
        before = path.stat().st_mtime_ns
        live.execute("DELETE FROM session WHERE id = 'ses_a'")
        live.commit()
        assert path.stat().st_mtime_ns == before and wal.stat().st_size > 0
        assert _why(linked_app, sid) == "transcript"
    finally:
        live.close()


def test_a_store_that_could_not_be_read_for_a_moment_is_asked_again(tmp_path: Path) -> None:
    app_kind: Any = type("Kind", (), {})()
    answers = [False, True]
    app_kind.stamp, app_kind.exists = (lambda _l: "same"), (lambda _l: answers.pop(0))
    found = resumable.Resumability(None, None, lambda _n: True)  # type: ignore[arg-type]
    assert [found._exists(app_kind, "db#s", False) for _ in range(3)] == [False, True, True]


def test_remote_ids_are_read_again_once_one_is_noted_and_never_kept_from_a_rolled_back_write(tmp_path: Path) -> None:
    db = Database(tmp_path / "m.db")
    db.migrate()
    repo = SqliteSessionRepository(db)
    repo.note_remote_ids("a", ["cse_1"])
    first = repo.remote_ids()
    first["cse_mine"] = "changed by its caller"
    assert repo.remote_ids() == {"cse_1": "a"}
    with pytest.raises(RuntimeError), db.transaction():
        repo.note_remote_ids("b", ["cse_2"])
        assert repo.remote_ids() == {"cse_1": "a", "cse_2": "b"}
        raise RuntimeError
    assert repo.remote_ids() == {"cse_1": "a"}
    repo.note_remote_ids("c", ["cse_1"])
    assert repo.remote_ids() == {"cse_1": "c"}


def test_an_archived_session_s_folder_is_spelled_anew_once_a_link_or_its_session_changes(
    make_app: Callable[..., FastAPI],
    tmp_path: Path,
) -> None:
    app = make_app()
    directory = app.state.directory
    real = tmp_path / "volume" / "app"
    real.mkdir(parents=True)
    home = tmp_path / "home"
    home.mkdir()
    directory.folder_paths = type(directory.folder_paths)(str(home))
    sid = _archived(app, real)

    def listed() -> Any:
        return next(s for s in directory.list() if s.id == sid)

    def forget() -> None:  # as after CACHE_SECONDS
        directory.folder_paths._known.clear()
        directory.folder_paths._read_home()
        directory.folder_paths.resolve(str(real))

    forget()
    first = listed()
    assert first.folder == str(real) and listed() is first  # nothing changed: the same
    (home / "app").symlink_to(real, target_is_directory=True)
    forget()
    assert listed().folder == str(home / "app")  # the same session, another spelling
    (home / "app").unlink()
    forget()
    assert listed().folder == str(real)
    store = app.state.archiver.archive_store
    store.place(sid, "parent")  # the same folder, another record
    assert listed().fork_of == "parent"


def test_a_list_is_shared_only_when_it_began_after_the_last_change_told(
    make_app: Callable[..., FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make_app()
    directory, bus = app.state.directory, app.state.bus
    made: list[int] = []
    build = directory._list
    monkeypatch.setattr(directory, "_list", lambda: made.append(1) or build())
    sid = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="before")).id
    bus.publish("sessions", None)
    assert [s.name for s in directory.list()] == ["before"]
    assert [s.name for s in directory.told_list()] == ["before"] and len(made) == 1
    directory.update(sid, UpdateSession(name="after"))
    bus.publish("sessions", None)
    assert [s.name for s in directory.told_list()] == ["after"] and len(made) == 2
    real = time.monotonic
    monkeypatch.setattr("muxtower.sessions.directory.time.monotonic", lambda: real() + SHARED_SECONDS)
    directory.told_list()
    assert len(made) == 3  # too old, whatever was told


async def test_a_change_during_the_settle_time_is_not_lost(
    make_app: Callable[..., FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The change comes while the loop settles after another; its event is dropped with the burst, and the list the
    first one's readers made is still young. What the loop then reads must have it."""
    app = make_app()
    teams, bus, directory = app.state.teams, app.state.bus, app.state.directory
    settling, go_on = asyncio.Event(), asyncio.Event()

    async def settle(_seconds: float) -> None:
        settling.set()
        await go_on.wait()
        go_on.clear()

    monkeypatch.setattr(placing.asyncio, "sleep", settle)
    seen: list[set[str]] = []
    placed = asyncio.Event()

    def place_new(t: Any) -> int:
        seen.append({s.name for s in t.directory.told_list()})
        loop.call_soon_threadsafe(placed.set)
        return 0

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(placing, "place_new", place_new)
    task = asyncio.create_task(placing.run_loop(teams, bus))
    try:
        await asyncio.wait_for(placed.wait(), 5)
        placed.clear()
        create = app.state.sessions.create
        await asyncio.to_thread(create, CreateSession(runtime="claude", cwd=str(tmp_path), name="one"))
        bus.publish("sessions", None)
        await asyncio.wait_for(settling.wait(), 5)
        await asyncio.to_thread(directory.list)  # what a client's stream made of the first change
        await asyncio.to_thread(create, CreateSession(runtime="claude", cwd=str(tmp_path), name="two"))
        bus.publish("sessions", None)
        go_on.set()
        await asyncio.wait_for(placed.wait(), 5)
        assert seen[-1] == {"one", "two"}
    finally:
        task.cancel()


def test_the_bus_says_when_a_topic_was_last_told_before_anyone_hears_it() -> None:
    bus = EventBus()
    assert bus.told_at("sessions") == float("-inf")
    before = time.monotonic()
    bus.publish("sessions", None)
    bus.publish("attention:x", None)
    assert before <= bus.told_at("sessions") <= time.monotonic()
    assert bus.told_at("attention:x") == float("-inf")  # not kept
