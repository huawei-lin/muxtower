"""The concierge's agent against the version its confinement was checked on (`concierge/verified.py`): another one
is logged and told to the owner once (an Inbox item), and never stops the concierge. Made-up data only."""

import logging
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.concierge.verified import installed_version, unverified
from muxtower.runtimes.concierge_config import ConciergeConfig
from muxtower.runtimes.spec import load_runtimes
from tests.fakes import FakeTmux

pytestmark = pytest.mark.usefixtures("signed_in")  # automatic: a signed-in runtime that can host it

HOST = ConciergeConfig(confine_args=["--x="], verified="2.1.346", version_args=["--version"])


def _says(text: str) -> Callable[[Sequence[str]], str]:
    return lambda _argv: text


def _fails(_argv: Sequence[str]) -> str:
    raise subprocess.TimeoutExpired("claude", 5)


def test_the_installed_version_is_the_first_dotted_number_it_prints() -> None:
    assert installed_version("claude", HOST, _says("2.1.346 (Claude Code)\n")) == "2.1.346"
    assert installed_version("claude", HOST, _says("no version here")) is None
    assert installed_version("claude", HOST.model_copy(update={"version_args": []}), _says("2.1.346")) is None


def test_another_version_is_logged_and_none_or_the_same_is_quiet(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, "muxtower.concierge"):
        assert unverified("claude", HOST, _says("2.1.346 (Claude Code)")) is None
        assert unverified("claude", HOST.model_copy(update={"verified": None}), _says("9.9.9")) is None
        assert unverified("claude", HOST, _fails) is None  # cannot be asked: logged, nothing blocked
        assert unverified("claude", HOST, _says("2.1.400 (Claude Code)")) == "2.1.400"
    assert "checked on 2.1.346" in caplog.text and "could not ask claude" in caplog.text


def test_claude_code_names_the_version_it_was_checked_on() -> None:
    host = load_runtimes(None)["claude-code"].config.concierge
    assert host is not None and host.verified == "2.1.347" and host.version_args == ["--version"]


def _inbox_texts(app: FastAPI) -> list[str]:
    return [item.text for item in app.state.inbox.inbox().items]


def test_the_owner_is_told_once_a_version_and_the_concierge_starts_all_the_same(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app(**{"concierge.enabled": True, "concierge.cwd": tmp_path / "c"})
    starts = app.state.concierge.starts
    starts.ask_version = _says("2.1.400 (Claude Code)")
    assert app.state.concierge.ensure() is True
    told = [t for t in _inbox_texts(app) if "2.1.400" in t]
    assert len(told) == 1 and "checked on 2.1.347" in told[0]
    starts.relaunch("a settings change")  # started again on the same version: not told again
    assert len([t for t in _inbox_texts(app) if "2.1.400" in t]) == 1
    starts.ask_version = _fails
    starts.relaunch("a settings change")  # cannot be asked: started all the same
    assert app.state.concierge.session_id is not None
