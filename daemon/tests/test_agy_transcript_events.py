"""HTTP transcript discovery with no process evidence and no real home or terminal."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.hooks import agy_bridge, agy_install, file_events
from muxtower.hooks.ports import HOOK_TOKEN_ENV
from muxtower.sessions.models import CreateSession
from muxtower.sessions.service import SessionService
from tests.fakes import FakeTmux

CID = "11111111-2222-4333-8444-555555555555"
OTHER = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


@dataclass
class Launch:
    sid: str
    headers: dict[str, str]
    path: Path
    events: Path

    def payload(self, **fields: object) -> dict[str, object]:
        return {
            "hookEventName": "Stop",
            "conversationId": CID,
            "rootConversationId": CID,
            "transcriptPath": str(self.path.with_name("transcript_full.jsonl")),
            "toolCall": {"args": "private"},
            "cwd": "private",
            "session_id": "private",
            **fields,
        }


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The process reader captures the default home when the app is built.
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture
def launch(app: FastAPI, tmp_path: Path, tmux: FakeTmux) -> Launch:
    agy_install.configure("hook", False, tmp_path / "state")
    sessions: SessionService = app.state.sessions
    sid = sessions.create(CreateSession(runtime="antigravity", cwd=str(tmp_path))).id
    pane = tmux.pane(sessions.record(sid).pane)
    headers = {"Authorization": "Bearer " + pane.env[HOOK_TOKEN_ENV], "X-Muxtower-Session": sid}
    path = tmp_path / ".gemini/antigravity-cli/brain" / CID / ".system_generated/logs/transcript.jsonl"
    path.parent.mkdir(parents=True)
    return Launch(sid, headers, path, sessions.hook_files / f"{sid}.events")


def test_only_public_marker_replays_without_activity(
    launch: Launch, app: FastAPI, client: TestClient, make_app: Callable[..., FastAPI]
) -> None:
    sessions: SessionService = app.state.sessions
    raw = json.dumps(launch.payload()).encode()
    report = agy_bridge.report(raw)
    assert set(report) == {"hookEventName", "conversationId", "transcriptPath"}
    for _ in range(2):
        assert client.post(agy_bridge.HOOK_PATH, json=report, headers=launch.headers).status_code == 200
    assert json.loads(launch.events.read_text()) == {
        "event": "Transcript",
        "conversationId": CID,
        "transcriptPath": str(launch.path),
    }
    assert sessions.live_of(launch.sid).hook_transcript == str(launch.path)
    assert (
        client.post(
            agy_bridge.HOOK_PATH, json={"hookEventName": "Stop", "terminationReason": "ERROR"}, headers=launch.headers
        ).status_code
        == 200
    )
    before = sessions.get(launch.sid)
    saved = sessions.repo.load_hook_state(launch.sid)
    assert before.state == "error"
    # The log can first appear after the event. Only the public sibling may be followed.
    launch.path.with_name("transcript_full.jsonl").write_text("private")
    launch.path.write_text('{"type":"PLANNER_RESPONSE","content":"Public reply"}\n')
    restarted = make_app()
    restarted.state.monitor.processes = None
    assert not restarted.state.monitor.tick().attention
    restored: SessionService = restarted.state.sessions
    assert restored.live_of(launch.sid).transcript == str(launch.path)
    assert restored.record(launch.sid).agent_id == CID
    assert restored.get(launch.sid).capabilities.conversation
    assert restored.get(launch.sid).state == before.state
    assert restored.get(launch.sid).updated_at == before.updated_at
    assert restored.repo.load_hook_state(launch.sid) == saved


def test_only_authenticated_matching_harness_resolves_paths(
    launch: Launch, app: FastAPI, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    resolve = Mock(side_effect=AssertionError("untrusted path reached filesystem"))
    monkeypatch.setattr(file_events, "transcript", resolve)
    stale = {**launch.headers, "Authorization": "Bearer previous"}
    assert client.post(agy_bridge.HOOK_PATH, json=launch.payload(), headers=stale).status_code == 401
    generic = {"hook_event_name": "Stop", "transcript_path": str(launch.path)}
    assert client.post("/v1/hooks/codex", json=generic, headers=launch.headers).status_code == 401
    sessions: SessionService = app.state.sessions
    record = sessions.record(launch.sid)
    record.runtime = "codex"
    sessions.repo.upsert(record)
    assert client.post(agy_bridge.HOOK_PATH, json=launch.payload(), headers=launch.headers).status_code == 401
    record.runtime = "antigravity"
    record.launch_home = str(launch.path.parent)
    sessions.repo.upsert(record)
    assert client.post(agy_bridge.HOOK_PATH, json=launch.payload(), headers=launch.headers).status_code == 200
    record.interrupted_at = datetime(2024, 1, 1, tzinfo=UTC)
    sessions.repo.upsert(record)
    assert client.post(agy_bridge.HOOK_PATH, json=launch.payload(), headers=launch.headers).status_code == 401
    resolve.assert_not_called()
    assert not launch.events.read_bytes()


def test_reject_invalid_hints_and_children(launch: Launch, app: FastAPI, client: TestClient) -> None:
    for fields in (
        {"conversationId": OTHER, "rootConversationId": OTHER},
        {"conversationId": "bad", "rootConversationId": "bad"},
        {"transcriptPath": "x" * 4097},
        {"transcriptPath": str(launch.path) + "\x00"},
        {"transcriptPath": str(launch.path.with_name("private.jsonl"))},
    ):
        assert (
            client.post(agy_bridge.HOOK_PATH, json=launch.payload(**fields), headers=launch.headers).status_code == 200
        )
    child = launch.payload(rootConversationId=OTHER)
    assert client.post(agy_bridge.HOOK_PATH, json=child, headers=launch.headers).status_code == 422
    assert not launch.events.read_bytes()
    assert app.state.sessions.live_of(launch.sid).hook_transcript is None


def test_symlink_checked_at_ingest_and_restart(
    launch: Launch, client: TestClient, make_app: Callable[..., FastAPI]
) -> None:
    private = launch.path.with_name("transcript_full.jsonl")
    private.write_text("private")
    launch.path.symlink_to(private)
    assert client.post(agy_bridge.HOOK_PATH, json=launch.payload(), headers=launch.headers).status_code == 200
    assert not launch.events.read_bytes()
    launch.path.unlink()
    launch.path.touch()
    assert client.post(agy_bridge.HOOK_PATH, json=launch.payload(), headers=launch.headers).status_code == 200
    assert launch.events.read_bytes()
    launch.path.unlink()
    launch.path.symlink_to(private)
    restarted = make_app()
    restarted.state.monitor.processes = None
    restarted.state.monitor.tick()
    live = restarted.state.sessions.live_of(launch.sid)
    assert live.hook_transcript is None and live.transcript is None


def test_never_append_through_symlink(launch: Launch, client: TestClient, tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.write_text("untouched")
    launch.events.unlink()
    launch.events.symlink_to(target)
    assert client.post(agy_bridge.HOOK_PATH, json=launch.payload(), headers=launch.headers).status_code == 200
    assert target.read_text() == "untouched"


def test_relaunch_drops_metadata_and_invalidates_token(
    launch: Launch, client: TestClient, app: FastAPI, tmux: FakeTmux
) -> None:
    sessions: SessionService = app.state.sessions
    assert client.post(agy_bridge.HOOK_PATH, json=launch.payload(), headers=launch.headers).status_code == 200
    assert launch.events.read_bytes()
    record = sessions.record(launch.sid)
    tmux.panes.clear()
    runtime = sessions.runtime_of(record)
    assert runtime is not None
    sessions.launch(runtime, record.cwd, [], None, hooks=True, again=record)
    assert client.post(agy_bridge.HOOK_PATH, json=launch.payload(), headers=launch.headers).status_code == 401
    assert not launch.events.read_bytes()
    assert sessions.live_of(launch.sid).hook_transcript is None


def test_report_during_replay_keeps_newer_hint(
    launch: Launch, client: TestClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    from muxtower.sessions import monitor

    assert client.post(agy_bridge.HOOK_PATH, json=launch.payload(), headers=launch.headers).status_code == 200
    other_path = str(launch.path).replace(CID, OTHER)
    newer = launch.payload(conversationId=OTHER, rootConversationId=OTHER, transcriptPath=other_path)

    def read_then_report(path: Path, offset: int, *, metadata: bool) -> tuple[int, list[file_events.FileEvent]]:
        batch = file_events.read_events(path, offset, metadata=metadata)
        assert client.post(agy_bridge.HOOK_PATH, json=newer, headers=launch.headers).status_code == 200
        return batch

    monkeypatch.setattr(monitor, "read_events", read_then_report)
    app.state.monitor.tick()
    assert app.state.sessions.live_of(launch.sid).hook_transcript == other_path
    assert len(launch.events.read_text().splitlines()) == 2
