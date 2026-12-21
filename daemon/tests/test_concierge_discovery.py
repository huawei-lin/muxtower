"""MCP clients can cache the very first tools/list, before tmux confirms startup."""

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.concierge.ports import ConciergeState
from muxtower.errors import Conflict
from muxtower.terminal.ports import PaneRef
from tests.fakes import FakeTmux, mcp_bearer
from tests.test_inbox_mcp import INBOX_TOOLS, _call, _rpc, _token_of

pytestmark = pytest.mark.usefixtures("signed_in")


@pytest.mark.parametrize("replacement", [False, True])
@pytest.mark.parametrize("fails", [False, True])
def test_first_discovery_during_startup(
    make_app: Callable[..., FastAPI],
    tmp_path: Path,
    tmux: FakeTmux,
    monkeypatch: pytest.MonkeyPatch,
    replacement: bool,
    fails: bool,
) -> None:
    app = make_app(**{"concierge.enabled": True, "concierge.cwd": tmp_path / "home"})
    concierge = app.state.concierge
    client = TestClient(app)
    if replacement:
        assert concierge.ensure()
    prior = concierge.session_id
    old_token = _token_of(tmux) if replacement else None
    started = tmux.started
    first = set()
    token = ""

    def tools(bearer: str) -> set[str]:
        return {t["name"] for t in _rpc(client, bearer, "tools/list").json()["result"]["tools"]}

    def discover(pane: PaneRef) -> str | None:
        nonlocal token
        token = mcp_bearer(tmux.pane(pane))
        first.update(tools(token))
        assert INBOX_TOOLS <= first
        assert first.isdisjoint({"fresh_start", "add_todo"})
        assert concierge.session_id == app.state.directory.concierge_id == prior
        for name in ("read_inbox", "fresh_start", "add_todo"):
            assert "unknown tool" in _call(client, token, name)["error"]["message"]
        if old_token:
            assert tools(old_token) == first
            assert not _call(client, old_token, "read_inbox")["result"]["isError"]
        return started(pane)

    monkeypatch.setattr(tmux, "started", discover)
    if fails:
        tmux.exits_with = "exited"
    if replacement:
        assert concierge.starts.relaunch("a settings change") is not fails
    elif fails:
        with pytest.raises(Conflict, match="exited"):
            concierge.ensure()
    else:
        assert concierge.ensure()
    if fails:
        assert _rpc(client, token, "tools/list").status_code == 401
        assert concierge.session_id == app.state.directory.concierge_id == prior
        if old_token:
            assert tools(old_token) == first
            assert not _call(client, old_token, "read_inbox")["result"]["isError"]
    else:
        assert tools(token) == first
        assert not _call(client, token, "read_inbox")["result"]["isError"]
        if old_token:
            assert _rpc(client, old_token, "tools/list").status_code == 401


@pytest.mark.parametrize("archive_fails", [False, True])
def test_failed_save_revokes_and_archives_only_the_candidate(
    make_app: Callable[..., FastAPI],
    tmp_path: Path,
    tmux: FakeTmux,
    monkeypatch: pytest.MonkeyPatch,
    archive_fails: bool,
) -> None:
    app = make_app(**{"concierge.enabled": True, "concierge.cwd": tmp_path / "home"})
    concierge = app.state.concierge
    client = TestClient(app)
    assert concierge.ensure()
    old_token = _token_of(tmux)
    prior = concierge.session_id
    pending = concierge.starts.pending
    token = ""
    candidate = ""

    def fail_save(state: ConciergeState) -> None:
        nonlocal token, candidate
        assert state.session_id and state.session_id != prior
        candidate = state.session_id
        token = _token_of(tmux, f"mxt-{candidate[:8]}")
        assert "unknown tool" in _call(client, token, "read_inbox")["error"]["message"]
        raise OSError("cannot save")

    def fail_archive(session_id: str) -> None:
        assert session_id == candidate
        raise OSError("cannot archive")

    with monkeypatch.context() as patch:
        patch.setattr(concierge.store, "save", fail_save)
        if archive_fails:
            patch.setattr(pending, "archive", fail_archive)
        with pytest.raises(OSError, match="cannot archive" if archive_fails else "cannot save"):
            concierge.starts.relaunch("a settings change")
    assert _rpc(client, token, "tools/list").status_code == 401
    assert concierge.session_id == concierge.store.load().session_id == app.state.directory.concierge_id == prior
    assert not _call(client, old_token, "read_inbox")["result"]["isError"]
    assert not concierge.ensure()
    assert pending.session_id is None
    assert app.state.directory.get(candidate).archived_at
    assert len(tmux.panes) == 1
