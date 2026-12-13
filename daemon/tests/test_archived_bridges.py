"""A tmux pane's Remote Control sessions (its bridge, and the earlier ones of each reconnect) end with it: once
the pane is archived none is listed on its own, Remote Control writing to one again never takes the pane's
archived entry out of the archive, a restart changes nothing, and archiving one by its id archives it on Remote
Control and keeps nothing twice. A Remote Control session nothing links to a muxtower session stays as it was:
listed, and archived or hidden by the rules of `endable.py` (made-up ids)."""

import dataclasses
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.app import create_app
from muxtower.config import load_settings
from muxtower.mcp.session_tools import ArchiveArgs
from muxtower.sessions.archived_bridges import archived_owners, bridges_of
from muxtower.sessions.archiving import Archiver
from muxtower.sessions.ended_bridges import EndedBridges
from muxtower.sessions.models import SessionSource
from muxtower.sessions.monitor import Monitor
from muxtower.sources.remote_control.service import RemoteControlSource
from tests.fakes import FakeTmux
from tests.rc_fakes import FakeRemoteControl, session
from tests.test_notify_text import session as view

LATER = "2030-01-01T00:00:00Z"  # after any archiving in these tests


class Panes:
    """The pane's Claude Code, on Remote Control as `remote_id` (a new one after each reconnect)."""

    def __init__(self, remote_id: str | None) -> None:
        self.remote = remote_id

    def remote_id(self, pane_pid: int, screen: str = "") -> str | None:
        return self.remote

    def transcript(self, pane_pid: int, screen: str = "") -> str | None:
        return None

    def name(self, pane_pid: int, screen: str = "") -> str | None:
        return None

    def running(self) -> dict[str, Any]:
        return {}


def _app(tmp_path: Path, port: FakeRemoteControl, tmux: FakeTmux) -> tuple[FastAPI, RemoteControlSource]:
    source = RemoteControlSource(port, {"env_box": "build-box"})
    source.tick()
    settings = load_settings(
        config_file=tmp_path / "none.toml", env={},
        overrides={"state_dir": tmp_path / "s", "config_dir": tmp_path / "c", "serve_ui": False},
    )  # fmt: skip
    return create_app(settings, tmux=tmux, run_loops=False, remote_control=source), source


def _auth(app: FastAPI) -> dict[str, str]:
    _, token = app.state.tokens.create(f"phone {len(app.state.tokens.list())}")
    return {"Authorization": f"Bearer {token}"}


def _ids(app: FastAPI) -> set[str]:
    return {s["id"] for s in TestClient(app).get("/v1/sessions", headers=_auth(app)).json()}


def _pane_on_remote_control(tmp_path: Path) -> tuple[FastAPI, RemoteControlSource, FakeRemoteControl, str]:
    """A pane whose Claude Code ran Remote Control as cse_before, then (reconnected) as cse_now."""
    tmux = FakeTmux()
    pane = tmux.add_pane("default", "launch", "claude")
    pane.info = dataclasses.replace(pane.info, pid=4242)
    port = FakeRemoteControl()
    port.sessions = [session("cse_before", title="Plan the launch"), session("cse_now", title="Plan the launch")]
    app, source = _app(tmp_path, port, tmux)
    panes = Panes("cse_before")
    Monitor(app.state.sessions, panes).tick()
    app.state.directory.list()  # its bridge kept as its (`note_remote_ids`)
    panes.remote = "cse_now"
    Monitor(app.state.sessions, panes).tick()
    (live,) = app.state.directory.list()
    return app, source, port, live.id


def test_a_live_pane_and_its_remote_control_sessions_list_as_one(tmp_path: Path) -> None:
    app, _, _, pane = _pane_on_remote_control(tmp_path)
    assert _ids(app) == {pane}
    assert app.state.directory.get("cse_now").id == pane and app.state.directory.get("cse_before").id == pane


def test_an_archived_panes_remote_control_sessions_stay_gone_also_after_a_restart(tmp_path: Path) -> None:
    app, source, port, pane = _pane_on_remote_control(tmp_path)
    assert TestClient(app).post(f"/v1/sessions/{pane}/archive", headers=_auth(app)).status_code == 204
    assert ("archive", "cse_now") in port.calls
    # Remote Control lists them again, run nowhere, written to since (its process closing): no row of their own,
    # and the pane's archived entry (its history) stays where it is.
    port.sessions = [
        session("cse_before", title="Plan the launch", environment_id=None, last_event_at=LATER),
        session("cse_now", title="Plan the launch", environment_id=None, last_event_at=LATER),
    ]
    source.tick()
    assert _ids(app) == {pane}
    assert app.state.directory.get(pane).archived_at is not None
    assert app.state.directory.get("cse_before").id == pane  # asked for by id: the archived pane

    again, _ = _app(tmp_path, port, FakeTmux())  # the daemon restarted; the pane is gone
    assert _ids(again) == {pane}
    assert again.state.directory.get(pane).archived_at is not None


def test_archiving_an_archived_panes_bridge_archives_it_on_remote_control_and_keeps_nothing_twice(
    tmp_path: Path,
) -> None:
    app, source, port, pane = _pane_on_remote_control(tmp_path)
    TestClient(app).post(f"/v1/sessions/{pane}/archive", headers=_auth(app))
    port.sessions = [session("cse_before", title="Plan the launch", environment_id=None, last_event_at=LATER)]
    source.tick()
    said = app.state.mcp.session_tools.archive_session(ArchiveArgs(session_id="cse_before"))
    assert said == (
        f"Archived cse_before: it was the Remote Control session of {pane}, which is archived already (kept to "
        "read under Archived)."
    )
    assert ("archive", "cse_before") in port.calls
    assert app.state.directory.archive_store.ids() == {pane}  # no second archived entry
    assert TestClient(app).post("/v1/sessions/cse_before/archive", headers=_auth(app)).status_code == 204


def test_the_background_pass_archives_an_archived_panes_bridges_on_remote_control(tmp_path: Path) -> None:
    app, source, port, pane = _pane_on_remote_control(tmp_path)
    TestClient(app).post(f"/v1/sessions/{pane}/archive", headers=_auth(app))
    port.sessions = [session("cse_before", title="Plan the launch", environment_id=None, last_event_at=LATER)]
    source.tick()
    archiver = app.state.mcp.session_tools.archiver
    assert EndedBridges(app.state.directory, archiver, dict).tick() == ["cse_before"]
    assert ("archive", "cse_before") in port.calls and app.state.directory.archive_store.ids() == {pane}


def test_a_cli_bridge_linked_to_nothing_is_listed_and_archived_like_any_that_runs_nowhere(tmp_path: Path) -> None:
    """Claude Code's, run nowhere now (no environment, no folder), and no muxtower session known as its: its
    fields cannot tell it from a CLI session that ran on a machine without muxtower, so it stays listed, and
    archiving it ends nothing and keeps it to read."""
    port = FakeRemoteControl()
    port.sessions = [
        session("cse_stray", title="Log in over SSH", environment_id=None, unread=True,
                tags=["remote-control-repl"], config={"origin": "claude_code_cli"}),
        session("cse_desk", title="Plan the launch", tags=["remote-control-sdk"]),  # the desktop app's, on a Mac
        session("cse_sdk", title="Draft the notes", config={"origin": "sdk"}),
    ]  # fmt: skip
    app, _ = _app(tmp_path, port, FakeTmux())
    by_id = {s.id: s for s in app.state.directory.list()}
    assert set(by_id) == {"cse_stray", "cse_desk", "cse_sdk"}
    stray = by_id["cse_stray"]
    assert stray.machine is None and stray.capabilities.archive and stray.capabilities.archive_ends
    archiver = app.state.mcp.session_tools.archiver
    assert EndedBridges(app.state.directory, archiver, dict).tick() == []  # nothing says whose it was

    said = app.state.mcp.session_tools.archive_session(ArchiveArgs(session_id="cse_stray"))
    assert said.startswith("Archived cse_stray") and ("archive", "cse_stray") in port.calls
    assert app.state.directory.get("cse_stray").archived_at is not None
    # The desktop app's and the SDK's run where muxtower cannot end them: only hidden, as before.
    for sid in ("cse_desk", "cse_sdk"):
        assert by_id[sid].capabilities.archive and not by_id[sid].capabilities.archive_ends
        assert app.state.mcp.session_tools.archive_session(ArchiveArgs(session_id=sid)).startswith(f"Hidden {sid}")
        assert ("archive", sid) not in port.calls and app.state.directory.get(sid).hidden


def test_a_nodes_archived_session_takes_its_bridges_with_it() -> None:
    """The hub lists a node's archived session as its node reports it: its bridge goes with it."""
    listed = [view(id="arm~ab12cd34", node="arm", archived_at="2026-12-01T10:00:00Z"), view(id="kept1234")]
    owners = archived_owners({"kept1234"}, listed)
    remote_ids = {"cse_node": "arm~ab12cd34", "cse_here": "kept1234", "cse_live": "live5678", "x": "x"}
    assert bridges_of(remote_ids, owners) == {"cse_node": "arm~ab12cd34", "cse_here": "kept1234"}


def test_the_bridge_of_a_nodes_archived_session_is_archived_on_remote_control() -> None:
    """Asked for by its id the hub answers with the node's archived session: archiving it archives the bridge."""
    done: list[str] = []
    archived = view(id="arm~ab12cd34", node="arm", archived_at="2026-12-01T10:00:00Z")
    bridge = view(id="cse_node", source=SessionSource.REMOTE_CONTROL, machine=None)
    remote = SimpleNamespace(get=lambda sid: bridge, archive=done.append)
    directory: Any = SimpleNamespace(get=lambda sid: archived, source_of=lambda sid: remote)
    assert Archiver(directory, SimpleNamespace()).archive("cse_node") is True  # type: ignore[arg-type]
    assert done == ["cse_node"]
