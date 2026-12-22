"""Explicit choices on a fresh simulated terminal only."""

import time

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict
from muxtower.runtimes.models import AgentState
from muxtower.sessions.live import HookState
from tests import screens
from tests.fakes import FakeTmux


@pytest.mark.parametrize(
    ("capture", "option", "keys"),
    [
        (screens.AGY_EDIT, "1", ["Enter"]),
        (screens.AGY_TOOL, "3", ["Down", "Down", "Enter"]),
        (screens.AGY_COMMAND, "1", ["Up", "Up", "Up", "Enter"]),
        (screens.AGY_QUESTION, "2", ["Down", "Enter"]),
    ],
)
def test_explicit_pick(app: FastAPI, tmux: FakeTmux, capture: str, option: str, keys: list[str]) -> None:
    pane = tmux.add_pane("default", "work", "agy")
    pane.screen = capture
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    approvals = app.state.approvals
    if capture == screens.AGY_QUESTION:
        # Questions are answered by a person: never auto-picked.
        with pytest.raises(Conflict):
            approvals.approve(record.id, None, strict=True)
        assert not pane.sent
    approvals.approve(record.id, option)
    assert pane.sent == [("key", key) for key in keys]


def test_default_approve_allows_once_only(app: FastAPI, tmux: FakeTmux) -> None:
    pane = tmux.add_pane("default", "work", "agy")
    pane.screen = screens.AGY_COMMAND
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    result = app.state.approvals.approve(record.id, None, strict=True)
    assert result.option == "1"  # "Yes, run command", not either "always allow"
    assert pane.sent == [("key", "Up"), ("key", "Up"), ("key", "Up"), ("key", "Enter")]


@pytest.mark.parametrize("capture", [screens.AGY_TRUST, screens.AGY_SIGN_IN, "Data Use", "Choose your color scheme:"])
def test_terminal_only(app: FastAPI, tmux: FakeTmux, capture: str) -> None:
    pane = tmux.add_pane("default", "work", "agy")
    pane.screen = capture
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    result = app.state.sessions.runtime_of(record).classify(capture)
    assert result.state == (AgentState.NEEDS_ANSWER if capture == screens.AGY_SIGN_IN else AgentState.NEEDS_TRUST)
    assert result.menu is None
    with pytest.raises(Conflict):
        app.state.approvals.approve(record.id, "1")
    app.state.approvals.deny(record.id)
    assert not pane.sent


def test_fresh_redraw(app: FastAPI, tmux: FakeTmux) -> None:
    pane = tmux.add_pane("default", "work", "agy")
    pane.screen = screens.AGY_EDIT
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    approvals = app.state.approvals
    for text in [screens.AGY_EDIT.replace("  2.", "> 2."), screens.AGY_EDIT + "\n" + screens.AGY_READY]:
        pane.screen = text
        with pytest.raises(Conflict):
            approvals.approve(record.id, "1")
        with pytest.raises(Conflict):
            approvals.deny(record.id)
    assert not pane.sent
    pane.screen = screens.AGY_EDIT
    approvals.deny(record.id)
    assert pane.sent == [("key", "Escape")]


def test_settled_hook_cannot_authorize_a_partial_dialog(app: FastAPI, tmux: FakeTmux) -> None:
    pane = tmux.add_pane("default", "work", "agy")
    pane.screen = screens.AGY_EDIT.rsplit("\n", 1)[0]
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    app.state.sessions.live_of(record.id).hook = HookState(AgentState.NEEDS_PERMISSION, time.monotonic() - 2)
    with pytest.raises(Conflict, match="not on screen"):
        app.state.approvals.approve(record.id, "1")
    with pytest.raises(Conflict, match="not on screen"):
        app.state.approvals.deny(record.id)
    assert not pane.sent


@pytest.mark.parametrize("capture", [screens.AGY_EDIT, screens.AGY_TOOL, screens.AGY_COMMAND, screens.AGY_QUESTION])
def test_retained_queue_requires_terminal(app: FastAPI, tmux: FakeTmux, capture: str) -> None:
    """Even a complete queued composer has its own cursor. Don't guess which one would take Enter."""
    pane = tmux.add_pane("default", "work", "agy")
    pane.screen = capture
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    runtime = app.state.sessions.runtime_of(record)
    assert runtime.classify(capture).menu is not None

    pane.screen = screens.AGY_QUEUED + "\n" + capture
    assert runtime.classify(pane.screen).menu is None
    assert runtime.parse_menu(pane.screen) is None
    with pytest.raises(Conflict):
        app.state.approvals.approve(record.id, "1")
    with pytest.raises(Conflict):
        app.state.approvals.deny(record.id)
    assert not pane.sent
