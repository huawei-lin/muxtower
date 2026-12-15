import io
import json
import sys
from pathlib import Path

import pytest

from muxtower.hooks import agy_event, file_events
from muxtower.hooks.events import apply_event
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.live import HookState, ScreenState, merge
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


def test_file_hook(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    config = tmp_path / ".gemini/config/hooks.json"
    config.parent.mkdir(parents=True)
    other = {"first": {}, "second": {}}
    config.write_text(json.dumps(other))
    file_events.configure(False)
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
    file_events.configure(True)
    assert list(json.loads(config.read_text()).items()) == list(other.items())


@pytest.mark.parametrize("state", [AgentState.BUSY, AgentState.IDLE])
def test_hook_behind_workspace_trust(state: AgentState) -> None:
    runtime = load_runtimes(None)["antigravity"]
    screen = ScreenState(runtime.classify(screens.AGY_TRUST), screens.AGY_TRUST, 1, dialog_authoritative=True)
    assert merge(HookState(state, 2), screen, 3).state == AgentState.NEEDS_TRUST
