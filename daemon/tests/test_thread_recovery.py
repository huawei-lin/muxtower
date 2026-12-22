"""Recovery and reporting when an agent writes its metadata asynchronously."""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from unittest.mock import Mock

import pytest
from fastapi import FastAPI

from muxtower.agents.codex import metadata
from muxtower.errors import Conflict
from tests import screens, test_pane_threads
from tests.test_pane_threads import OTHER, SIDE, THREAD, Pane

pane = test_pane_threads.pane


def index(p: Pane, thread: str) -> None:
    with closing(sqlite3.connect(p.home / "state_5.sqlite")) as db:
        db.execute("CREATE TABLE threads(id TEXT, rollout_path TEXT)")
        db.execute("INSERT INTO threads VALUES (?,?)", (thread, str(p.path(thread))))
        db.commit()


@pytest.mark.parametrize("stale", [None, "gone", "mismatch"])
def test_guard_notifies_once_without_reporting_side_activity(
    pane: Pane, monkeypatch: pytest.MonkeyPatch, stale: str | None
) -> None:
    p = pane
    p.hook("SessionStart")
    index(p, SIDE)
    before = p.sessions.get(p.sid)
    publish, wake, write = Mock(), Mock(), Mock()
    monkeypatch.setattr(p.app.state.bus, "publish", publish)
    monkeypatch.setattr(p.monitor, "wake", wake)
    monkeypatch.setattr(p.app.state.writes, "record", write)
    path = str(p.home / "missing") if stale == "gone" else str(p.path(THREAD)) if stale else None
    for _ in range(2):
        p.hook("PostToolUse", SIDE, transcript_path=path, tool_name="Write")
    assert p.sessions.live_of(p.sid).multiple_threads
    assert p.sessions.get(p.sid).updated_at == before.updated_at
    publish.assert_called_once_with("sessions", None)
    wake.assert_called_once_with()
    write.assert_not_called()


def test_new_before_first_complete_record(pane: Pane) -> None:
    p = pane
    p.hook("Stop", last_assistant_message="previous")
    p.capture(screens.CODEX_IDLE)
    p.path(OTHER).write_text("")
    p.hook("SessionStart", OTHER)
    assert p.sessions.live_of(p.sid).main_thread == THREAD
    p.file(OTHER)
    p.hook("UserPromptSubmit", OTHER)
    p.hook("Stop", THREAD, last_assistant_message="late")
    p.capture(screens.CODEX_WORKING)
    assert p.sessions.record(p.sid).agent_id == OTHER
    assert p.sessions.get(p.sid).last_message is None


def test_legacy_snapshot_recovers_without_unverified_message(pane: Pane, make_app: Callable[..., FastAPI]) -> None:
    p = pane
    p.hook("Stop", last_assistant_message="unverified")
    p.capture(screens.CODEX_IDLE)
    index(p, THREAD)
    hook = p.sessions.live_of(p.sid).hook
    hook.launch = None
    p.sessions.repo.save_hook_state(p.sid, hook.dump(), None)
    (p.fds / "3").symlink_to(p.path(THREAD))
    p.start(make_app)
    p.capture(screens.CODEX_IDLE)
    assert p.sessions.get(p.sid).last_message is None
    assert p.sessions.get(p.sid).state == "idle"
    assert p.sessions.transcript_of(p.sid) == str(p.path(THREAD))
    p.hook("Stop", last_assistant_message="verified")
    assert p.sessions.get(p.sid).last_message == "verified"


def test_existing_unsent_button_cannot_retry_in_another_composer(pane: Pane) -> None:
    p = pane
    p.hook("SessionStart")
    checks = p.app.state.terminal.submits
    record = p.sessions.record(p.sid)
    checks.clock = lambda: 0
    checks.expect(p.sid, record.pane, p.sessions.runtime_of(record), "hello", 0, [])
    checks.pressed(p.sid)
    p.pane.screen = "› hello\n\n  ? for shortcuts\n"
    for now in (10, 20, 30):  # its Enter pressed again twice, then given up on
        checks.clock = lambda now=now: now
        checks.check()
    waiting = checks.unsent(p.sid)
    assert waiting
    p.hook("SessionStart", SIDE)
    before = list(p.pane.sent)
    with pytest.raises(Conflict, match="Terminal"):
        checks.resolve(p.sid, waiting.id, send=True)
    assert p.pane.sent == before


@pytest.mark.parametrize("opened", [False, True])
def test_metadata_read_once_per_version(pane: Pane, monkeypatch: pytest.MonkeyPatch, opened: bool) -> None:
    p = pane
    p.hook("SessionStart")
    path = p.path(THREAD)
    if opened:
        (p.fds / "3").symlink_to(path)
    read = Mock(wraps=metadata.metadata)
    monkeypatch.setattr(metadata, "metadata", read)
    for _ in range(3):
        p.capture(screens.CODEX_IDLE)
        assert p.sessions.transcript_of(p.sid) == str(path)
    read.assert_called_once_with(str(path))
    path.write_text("")
    p.capture(screens.CODEX_IDLE)
    assert p.sessions.transcript_of(p.sid) is None
    p.file(THREAD)
    p.capture(screens.CODEX_IDLE)
    assert p.sessions.transcript_of(p.sid) == str(path)
    p.path(OTHER).replace(path)  # A different standalone thread under the old file name.
    p.capture(screens.CODEX_IDLE)
    assert p.sessions.transcript_of(p.sid) is None
    p.file(OTHER, attached_thread=True)
    p.path(OTHER).replace(path)
    p.capture(screens.CODEX_IDLE)
    assert p.sessions.transcript_of(p.sid) is None


def test_index_follows_links_only_inside_the_account(pane: Pane) -> None:
    p = pane
    index(p, THREAD)
    db = p.home / "state_5.sqlite"
    target = db.rename(p.home / "index.sqlite")
    db.symlink_to(target)
    assert metadata.indexed(str(p.home), THREAD) == str(p.path(THREAD))
    other = p.home / "other"
    other.mkdir()
    (other / db.name).symlink_to(target)
    assert metadata.indexed(str(other), THREAD) is None


def test_valid_path_without_reported_id_cannot_drive_main(pane: Pane, monkeypatch: pytest.MonkeyPatch) -> None:
    p = pane
    p.hook("Stop", last_assistant_message="verified")
    before = p.sessions.get(p.sid)
    submitted, writes, publish = Mock(), Mock(), Mock()
    monkeypatch.setattr(p.sessions, "prompt_submitted", submitted)
    monkeypatch.setattr(p.app.state.writes, "record", writes)
    monkeypatch.setattr(p.app.state.bus, "publish", publish)
    for name in ("UserPromptSubmit", "PostToolUse", "Stop"):
        p.hook(name, None, transcript_path=str(p.path(THREAD)), tool_name="Write", last_assistant_message="unknown")
    assert p.sessions.get(p.sid) == before
    assert not submitted.called and not writes.called and not publish.called
    p.hook("Stop", None, transcript_path=str(p.path(SIDE)), last_assistant_message="side")
    assert p.sessions.live_of(p.sid).multiple_threads
    assert p.sessions.get(p.sid).last_message == "verified"


def test_old_root_cannot_rebind_before_first_capture(pane: Pane, make_app: Callable[..., FastAPI]) -> None:
    p = pane
    p.hook("SessionStart", OTHER)
    p.capture(screens.CODEX_IDLE)
    hook = p.sessions.live_of(p.sid).hook
    hook.launch = None
    p.sessions.repo.save_hook_state(p.sid, hook.dump(), None)
    p.start(make_app)
    before = p.sessions.get(p.sid)
    p.hook("Stop", THREAD, last_assistant_message="late")
    assert p.sessions.get(p.sid) == before
    assert not p.sessions.live_of(p.sid).main_thread
    p.hook("Stop", OTHER, last_assistant_message="current")
    assert p.sessions.get(p.sid).last_message == "current"


def test_shared_lookup_hint_and_open_file_share_one_read(pane: Pane, monkeypatch: pytest.MonkeyPatch) -> None:
    p = pane
    p.hook("SessionStart")
    index(p, THREAD)
    with closing(sqlite3.connect(p.home / "state_5.sqlite")) as db:
        db.execute("ALTER TABLE threads ADD COLUMN archived INTEGER DEFAULT 0")
        db.commit()
    process = p.fds.parent
    (process / "cmdline").write_bytes(b"codex\0resume\0" + THREAD.encode() + b"\0")
    (process / "cwd").symlink_to(p.home)
    read = Mock(wraps=metadata.metadata)
    monkeypatch.setattr(metadata, "metadata", read)
    p.capture(screens.CODEX_IDLE)
    assert p.sessions.live_of(p.sid).remote_id == THREAD
    fd = p.fds / "3"
    fd.symlink_to(p.path(THREAD))
    p.capture(screens.CODEX_IDLE)
    fd.unlink()
    p.capture(screens.CODEX_IDLE)
    read.assert_called_once_with(str(p.path(THREAD)))
    p.path(OTHER).replace(p.path(THREAD))
    p.capture(screens.CODEX_IDLE)
    assert p.sessions.transcript_of(p.sid) is None
    assert p.sessions.live_of(p.sid).remote_id is None
