"""A session whose agent is not running (a Remote Control CLI session whose process ended, shown where it last
ran, offline) takes no input: a message is refused, and a team task waits, never counted delivered."""

from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from muxtower.app import create_app
from muxtower.config import load_settings
from muxtower.sources.remote_control.service import RemoteControlSource
from tests.fakes import FakeTmux
from tests.rc_fakes import FakeRemoteControl, session


def test_an_offline_remote_control_session_takes_no_message_and_its_task_waits(tmp_path: Path) -> None:
    port = FakeRemoteControl()
    port.sessions = [session("cse_1", environment_id=None)]  # its CLI ended: no environment
    source = RemoteControlSource(port, {})
    settings = load_settings(
        config_file=tmp_path / "none.toml", env={},
        overrides={"state_dir": tmp_path / "state", "config_dir": tmp_path / "config", "serve_ui": False},
    )  # fmt: skip
    app = create_app(settings, tmux=FakeTmux(), run_loops=False, remote_control=source)
    source.places = SimpleNamespace(load=lambda: {"cse_1": ("mac", "/w")}, save=lambda *_: None)  # type: ignore[assignment]
    source._places = None  # where it last ran, as kept
    source.tick()
    assert app.state.directory.get("cse_1").offline
    client = TestClient(app)
    auth = {"Authorization": f"Bearer {app.state.tokens.create('phone')[1]}"}
    refused = client.post("/v1/sessions/cse_1/input", json={"text": "hi", "enter": True}, headers=auth)
    assert refused.status_code == 409 and "its agent is not running on mac" in refused.json()["detail"]
    tasks = app.state.team_tasks
    tasks.send(None, "phone", "cse_1", "Ship it.", wait=False)
    tasks.deliver()
    assert [t.status for t in tasks.repo.held()] == ["held"]  # retried, never counted delivered
    assert not [c for c in port.calls if c[0] == "message"]  # nothing sent to it
