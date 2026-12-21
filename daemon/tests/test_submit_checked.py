"""`Capabilities.submit_checked`: said for a pane whose runtime confirms a typed message's Enter (`[submit]`), so the
app may trust delivery of input its conversation never records; not for one without, nor from an older daemon."""

from collections.abc import Callable

from fastapi import FastAPI

from muxtower.sessions.models import Capabilities
from tests import screens
from tests.fakes import FakeTmux


def test_a_pane_says_whether_its_runtime_checks_submission(make_app: Callable[..., FastAPI], tmux: FakeTmux) -> None:
    app = make_app()
    checked = tmux.add_pane("default", "work", "claude")
    checked.screen = screens.IDLE_BOX
    tmux.add_pane("default", "other", "opencode")
    app.state.monitor.tick()
    by_runtime = {s.runtime: s.capabilities.submit_checked for s in app.state.directory.list()}
    runtimes = app.state.sessions.runtimes
    assert runtimes.get("claude-code").config.submit is not None and runtimes.get("opencode").config.submit is None
    assert by_runtime == {"claude-code": True, "opencode": False}


def test_an_older_daemon_without_it_reads_as_unchecked() -> None:
    older = {"screen": True, "conversation": True, "keys": [], "resize": True, "terminate": True, "rename": True}
    assert Capabilities.model_validate(older).submit_checked is False
