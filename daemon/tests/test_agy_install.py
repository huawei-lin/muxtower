"""Configuration on a simulated machine. No real agent or user settings."""

import json
import shlex
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from muxtower.cli import main as cli
from muxtower.config import load_settings
from muxtower.hooks import agy_install as bridge
from muxtower.hooks import agy_settings, file_events
from muxtower.hooks.relay import write_private


@pytest.fixture
def state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = tmp_path / "local state"
    monkeypatch.setattr(bridge, "stable_python", lambda: "/example path/python")
    settings = load_settings(config_file=tmp_path / "none.toml", env={}, overrides={"state_dir": folder})
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    return folder


def test_install_independent_bridges(state: Path) -> None:
    config = Path.home() / ".gemini/config"
    hooks = config / "hooks.json"
    mcp = config / "mcp_config.json"
    assert not bridge.enabled(state, "hook") and not bridge.enabled(state, "mcp")
    cli.main(["local-hook", "agy-http", "remove"])
    assert not config.exists()
    config.mkdir(parents=True)
    other: dict[str, object] = {"other": {"Stop": []}}
    hooks.write_text(json.dumps(other))
    servers = {"mcpServers": {"other": {"command": "example"}}, "extra": True}
    mcp.write_text(json.dumps(servers))
    cli.main(["local-hook", "agy-http", "install"])
    assert bridge.enabled(state, "hook") and not bridge.enabled(state, "mcp")
    assert json.loads(mcp.read_text()) == servers
    copy = state / "hooks/agy_bridge.py"
    assert copy.read_bytes() == bridge.BRIDGE.read_bytes()
    assert copy.stat().st_mode & 0o777 == 0o600
    entry = json.loads(hooks.read_text())[agy_settings.HTTP_TAG]
    argv = ["/example path/python", "-I", "-S", str(copy)]
    assert shlex.split(entry["Stop"][0]["command"]) == [*argv, "hook"]
    assert entry["PreToolUse"] == [{"matcher": ".*", "hooks": entry["Stop"]}]
    cli.main(["local-hook", "agy-mcp", "install"])
    assert bridge.enabled(state, "mcp") and bridge.enabled(state, "hook")
    definition = json.loads(mcp.read_text())["mcpServers"]["muxtower"]
    assert [definition["command"], *definition["args"]] == [*argv, "mcp"]
    before = mcp.read_bytes()
    cli.main(["local-hook", "agy-mcp", "install"])
    assert mcp.read_bytes() == before
    cli.main(["local-hook", "agy-http", "remove"])
    assert json.loads(hooks.read_text()) == other
    assert not bridge.enabled(state, "hook") and bridge.enabled(state, "mcp")
    cli.main(["local-hook", "agy-mcp", "remove"])
    assert json.loads(mcp.read_text()) == servers
    assert copy.is_file() and not bridge.enabled(state, "mcp")


def test_exclusive_event_source(state: Path) -> None:
    file_events.configure(False, state)
    with pytest.raises(ValueError):
        bridge.configure("hook", False, state)
    assert file_events.installed_note()
    file_events.configure(True, state)
    bridge.configure("hook", False, state)
    with pytest.raises(ValueError):
        file_events.configure(False, state)
    assert bridge.enabled(state, "hook")


@pytest.mark.parametrize(
    "raw",
    [
        "[]",
        "bad",
        '{"mcpServers":null}',
        '{"mcpServers":{"muxtower":{"command":"other"}}}',
        '{"x":{"k":1,"k":2}}',
        '{"x":NaN}',
        '{"x":0.1234567890123456789}',
        "[" * 2000,
        " " * (agy_settings.LIMIT + 1),
    ],
)
def test_refuse_unowned_or_lossy_config(state: Path, raw: str) -> None:
    path = Path.home() / ".gemini/config/mcp_config.json"
    path.parent.mkdir(parents=True)
    path.write_text(raw)
    for remove in (True, False):
        with pytest.raises(ValueError):
            bridge.configure("mcp", remove, state)
    assert path.read_text() == raw
    assert not state.exists()


def test_custom_state_or_edited_server(state: Path) -> None:
    bridge.configure("mcp", False, state)
    path = Path.home() / ".gemini/config/mcp_config.json"
    other = state.with_name("different")
    with pytest.raises(ValueError):
        bridge.configure("mcp", True, other)
    data = json.loads(path.read_text())
    data["mcpServers"]["muxtower"]["disabled"] = 0
    path.write_text(json.dumps(data))
    assert not bridge.enabled(state, "mcp")
    for remove in (True, False):
        with pytest.raises(ValueError):
            bridge.configure("mcp", remove, state)
    assert path.read_text() == json.dumps(data)


def test_refuse_links(state: Path) -> None:
    path = Path.home() / ".gemini/config/hooks.json"
    other = Path.home() / "other"
    other.mkdir()
    path.parent.parent.mkdir()
    path.parent.symlink_to(other)
    with pytest.raises(ValueError):
        bridge.configure("hook", False, state)
    assert not list(other.iterdir())
    path.parent.unlink()
    path.parent.mkdir()
    path.symlink_to(other / "missing")
    with pytest.raises(ValueError):
        bridge.configure("hook", False, state)
    assert path.is_symlink() and not state.exists()


def test_concurrent_edits(state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: bridge.configure("hook", False, state), range(8)))
    assert bridge.enabled(state, "hook")
    path = Path.home() / ".gemini/config/hooks.json"
    original = write_private

    def edited(copy: Path, text: str) -> Path:
        path.write_text('{"owner":true}')
        return original(copy, text)

    monkeypatch.setattr(bridge, "write_private", edited)
    with pytest.raises(ValueError):
        bridge.configure("hook", False, state)
    assert json.loads(path.read_text()) == {"owner": True}
    assert not bridge.enabled(state, "hook")


def test_sibling_venv_python_alias_matches_and_other_venv_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Installing with `.venv/bin/python` must remain enabled when the daemon runs as `.venv/bin/python3`
    (a sibling symlink to the same interpreter), while a different venv's interpreter is still rejected."""
    monkeypatch.setenv("HOME", str(tmp_path))
    state_dir = tmp_path / "state"
    real_py = tmp_path / "real-python"
    real_py.write_text("#!/bin/sh\n")
    venv_a = tmp_path / "venv-a" / "bin"
    venv_b = tmp_path / "venv-b" / "bin"
    venv_a.mkdir(parents=True)
    venv_b.mkdir(parents=True)
    py_a = venv_a / "python"
    py3_a = venv_a / "python3"
    py3_b = venv_b / "python3"
    py_a.symlink_to(real_py)
    py3_a.symlink_to(real_py)
    py3_b.symlink_to(real_py)

    monkeypatch.setattr(bridge, "stable_python", lambda: str(py_a))
    bridge.configure("hook", False, state_dir)
    bridge.configure("mcp", False, state_dir)
    assert bridge.enabled(state_dir, "hook")
    assert bridge.enabled(state_dir, "mcp")

    # Daemon running as sibling python3 in the same venv recognizes both bridges.
    monkeypatch.setattr(bridge, "stable_python", lambda: str(py3_a))
    assert bridge.enabled(state_dir, "hook")
    assert bridge.enabled(state_dir, "mcp")

    # A different venv pointing at the same base interpreter is still rejected.
    monkeypatch.setattr(bridge, "stable_python", lambda: str(py3_b))
    assert not bridge.enabled(state_dir, "hook")
    assert not bridge.enabled(state_dir, "mcp")
    with pytest.raises(ValueError):
        bridge.configure("hook", True, state_dir)

    # Removal from the sibling alias in the same venv succeeds cleanly.
    monkeypatch.setattr(bridge, "stable_python", lambda: str(py3_a))
    bridge.configure("hook", True, state_dir)
    bridge.configure("mcp", True, state_dir)
    assert not bridge.enabled(state_dir, "hook")
    assert not bridge.enabled(state_dir, "mcp")
