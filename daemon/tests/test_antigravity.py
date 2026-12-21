import io
import json
import shlex
import sys
from pathlib import Path

import pytest

from muxtower.agents.agy import transcript
from muxtower.hooks import agy_event, file_events
from muxtower.hooks.events import apply_event
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.live import HookState, ScreenState, merge
from muxtower.sessions.transcripts import Transcripts
from tests import screens


def test_terminal_runtime(tmp_path: Path) -> None:
    runtime = load_runtimes(None)["antigravity"]
    config = runtime.config
    assert config.binary == "agy" and not config.mcp_env
    assert config.prompt_args == ["--prompt-interactive={prompt}"]
    assert config.resume == ["--conversation"]
    assert runtime.classify("Choose your color scheme:   │ preview\n✗ error: sample").state == AgentState.NEEDS_TRUST
    assert runtime.classify("Data Use").state == AgentState.NEEDS_TRUST
    assert runtime.classify("Review the Data Use settings").state == AgentState.UNKNOWN
    assert runtime.classify(screens.AGY_TRUST).state == AgentState.NEEDS_TRUST
    assert runtime.classify(screens.AGY_TRUST + "\n" + screens.AGY_READY).state == AgentState.IDLE
    assert runtime.classify(screens.AGY_BUSY).state == AgentState.BUSY
    (tmp_path / "antigravity.toml").write_text('name="antigravity"\nbinary="agy-headless"')
    assert load_runtimes(tmp_path)["antigravity"].config.binary == "agy-headless"


def test_queued_message_replaces_cancel_hint() -> None:
    runtime = load_runtimes(None)["antigravity"]
    queued = screens.AGY_QUEUED
    assert runtime.classify("Previous reply\n" + queued).state == AgentState.BUSY
    assert runtime.classify(queued.replace("⣯", " ")).state == AgentState.UNKNOWN
    assert runtime.classify(queued.replace("▸", " ")).state == AgentState.UNKNOWN
    assert runtime.classify(queued.splitlines()[-1]).state == AgentState.UNKNOWN
    assert runtime.classify(queued + "\n" + screens.AGY_TRUST).state == AgentState.NEEDS_TRUST
    assert runtime.classify(queued + "\n" + screens.AGY_READY).state == AgentState.IDLE


def test_new_error_takes_precedence_over_queued_screen() -> None:
    runtime = load_runtimes(None)["antigravity"]
    screen = ScreenState(runtime.classify(screens.AGY_QUEUED), screens.AGY_QUEUED, 1)
    assert merge(HookState(AgentState.ERROR, 2), screen, 3).state == AgentState.ERROR


def test_file_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / ".gemini/config/hooks.json"
    config.parent.mkdir(parents=True)
    other = {"first": {"command": "echo }"}, "second": {"value": "another } brace"}}
    config.write_text(json.dumps(other))
    file_events.configure(False, tmp_path)
    assert file_events.installed_note()
    assert list(json.loads(config.read_text())) == [*other, file_events.TAG]
    monkeypatch.setenv("MUXTOWER_EVENT_DIR", str(tmp_path))
    monkeypatch.delenv("MUXTOWER_SESSION_ID", raising=False)
    agy_event.append()
    monkeypatch.setenv("MUXTOWER_SESSION_ID", "0123456789ab")
    path = tmp_path / "0123456789ab.events"
    path.touch()
    for name in ("PreInvocation", "Stop"):
        body = dict(hookEventName=name, conversationId="example", transcriptPath=str(tmp_path), lastUserInput="skip")
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(body)))
        agy_event.append()
    assert set(json.loads(path.read_text().splitlines()[0])) == {"event", "conversationId", "transcriptPath", "ts"}
    offset, events = file_events.read_events(path, 0)
    assert [apply_event(None, e).state for e in events] == [AgentState.BUSY, AgentState.IDLE]
    assert file_events.read_events(path, offset) == (offset, [])
    file_events.configure(True, tmp_path)
    assert config.read_text() == json.dumps(other)
    assert not file_events.installed_note()
    config.unlink()
    file_events.configure(False, tmp_path)
    file_events.configure(True, tmp_path)
    assert not config.exists()


@pytest.mark.parametrize("state", [AgentState.BUSY, AgentState.IDLE])
def test_hook_behind_workspace_trust(state: AgentState) -> None:
    runtime = load_runtimes(None)["antigravity"]
    screen = ScreenState(runtime.classify(screens.AGY_TRUST), screens.AGY_TRUST, 1, dialog_authoritative=True)
    assert merge(HookState(state, 2), screen, 3).state == AgentState.NEEDS_TRUST


def test_transcript_identity_and_paging(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    cid = "11111111-2222-4333-8444-555555555555"
    folder = tmp_path / ".gemini/antigravity-cli/brain" / cid / ".system_generated/logs"
    folder.mkdir(parents=True)
    path = folder / "transcript.jsonl"
    full = str(folder / "transcript_full.jsonl")
    assert transcript(cid, full) == str(path)
    assert transcript("wrong", full) is None
    assert transcript(cid, str(tmp_path / "transcript.jsonl")) is None
    path.symlink_to(tmp_path / "elsewhere")
    assert transcript(cid, full) is None
    path.unlink()
    rows = [
        dict(type="USER_INPUT", content="<USER_REQUEST> Read it </USER_REQUEST>hidden"),
        dict(
            type="PLANNER_RESPONSE", thinking="private", tool_calls=[dict(name="read_file", args={"Path": '"sample"'})]
        ),
        dict(type="GENERIC", content="raw result"),
        dict(type="PLANNER_RESPONSE", content="Done", thinking="hidden"),
        dict(type="ERROR", content="Try again"),
    ]
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    reader = Transcripts()
    key = load_runtimes(None)["antigravity"].config.transcript
    result = reader.conversation("sample", str(path), 0, 10, key)
    assert result.thread == cid
    assert [(item.kind, item.text) for item in result.items] == [
        ("prompt", "Read it"),
        ("tool", "sample"),
        ("reply", "Done"),
        ("result", "Try again"),
    ]
    assert [item.thinking for item in result.items] == [None, "private", "hidden", None]
    assert result.items[-1].status == "error"
    page = reader.conversation("sample", str(path), result.items[0].seq, 2, key)
    assert page.items == result.items[1:3]
    assert reader.window("sample", str(path), result.items[1].seq, 2, key).items == page.items
    assert reader.poll({"sample": str(path)}) == {}


def test_upgrade_local_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / ".gemini/config/hooks.json"
    config.parent.mkdir(parents=True)
    other = {"first": {"command": "echo }"}, "last": {}}
    config.write_text(json.dumps({"first": other["first"], file_events.TAG: {"old": True}, "last": {}}))
    state = tmp_path / "local state"
    monkeypatch.setattr(file_events.install, "stable_python", lambda: "/opt/example/bin/python")
    file_events.configure(False, state)
    data = json.loads(config.read_text())
    entry = data.pop(file_events.TAG)
    assert list(data.items()) == list(other.items())
    copy = state / "hooks" / file_events.EVENT_COPY
    assert shlex.split(entry["Stop"][0]["command"]) == ["/opt/example/bin/python", "-I", "-S", str(copy)]
    assert copy.read_bytes() == Path(agy_event.__file__).read_bytes()
    copy.write_text("old")
    copy.chmod(0o644)
    file_events.configure(False, state)
    assert copy.stat().st_mode & 0o777 == 0o600
    assert copy.read_bytes() == Path(agy_event.__file__).read_bytes()
    file_events.configure(True, state)
    assert json.loads(config.read_text()) == other


def test_event_limits_and_partial_write(tmp_path: Path) -> None:
    path = tmp_path / "sample.events"
    stop = b'{"event":"Stop"}\n'
    # The tail of an oversized line can itself look like a valid event.
    path.write_bytes(b"x" * file_events.TICK_BYTES + stop + stop + stop[:-1])
    offset, events = file_events.read_events(path, 0)
    assert (offset, events) == (file_events.TICK_BYTES, [])
    offset, events = file_events.read_events(path, offset)
    assert [e.hook_event_name for e in events] == ["Stop"]
    assert offset == file_events.TICK_BYTES + 2 * len(stop)
    with path.open("ab") as f:
        f.write(b"\n")
    offset, events = file_events.read_events(path, offset)
    assert [e.hook_event_name for e in events] == ["Stop"]
    assert offset == path.stat().st_size


def test_refuse_lossy_hook_update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / ".gemini/config/hooks.json"
    config.parent.mkdir(parents=True)
    original = '{"keep":{"command":"echo }"}}'
    config.write_text(original)
    # JSON would silently turn an integer key into a string.
    monkeypatch.setattr(file_events, "_entry", lambda copy: {1: "invalid"})
    with pytest.raises(ValueError, match="unexpected change"):
        file_events.configure(False, tmp_path)
    assert config.read_text() == original
    assert not (tmp_path / "hooks" / file_events.EVENT_COPY).exists()
