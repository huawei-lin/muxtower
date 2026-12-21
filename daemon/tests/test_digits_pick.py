"""`Capabilities.digits_pick`: said for a pane whose runtime's dialogs pick an option by its number (`[approve]
digits_pick`), so the app may send a digit as a key while one shows; no shipped runtime says it yet (not seen to
hold on a real dialog), nor does an older daemon."""

from collections.abc import Callable

from fastapi import FastAPI

from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.models import Capabilities
from tests import screens
from tests.fakes import FakeTmux


def test_no_shipped_runtime_says_its_dialogs_take_digits() -> None:
    assert [name for name, runtime in load_runtimes(None).items() if runtime.config.approve.digits_pick] == []


def test_a_pane_says_it_when_its_runtime_does(make_app: Callable[..., FastAPI], tmux: FakeTmux) -> None:
    app = make_app()
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.IDLE_BOX
    app.state.monitor.tick()
    assert [s.capabilities.digits_pick for s in app.state.directory.list()] == [False]
    app.state.sessions.runtimes.get("claude-code").config.approve.digits_pick = True
    app.state.monitor.tick()
    assert [s.capabilities.digits_pick for s in app.state.directory.list()] == [True]


def test_an_older_daemon_without_it_reads_as_off() -> None:
    older = {"screen": True, "conversation": True, "keys": [], "resize": True, "terminate": True, "rename": True}
    assert Capabilities.model_validate(older).digits_pick is False
