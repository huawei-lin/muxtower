import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.infra.login_tmux import LoginTmux
from muxtower.terminal.ports import PaneRef


class TracedTmux(LoginTmux):
    def __init__(self) -> None:
        super().__init__()
        self.commands: list[tuple[str, ...]] = []

    def _run(
        self, socket: str, *args: str, check: bool = True, stdin: str | None = None, within: list[str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        self.commands.append(args)
        return super()._run(socket, *args, check=check, stdin=stdin, within=within)


@pytest.fixture
def state() -> Iterator[Path]:
    """A state dir short enough for a socket path (pytest's tmp_path can pass a Unix socket's ~104 bytes)."""
    if not LoginTmux().installed():
        pytest.skip("tmux is not installed")
    with tempfile.TemporaryDirectory(prefix="mxt-") as folder:
        yield Path(folder)


def test_login_tmux_keeps_little_history_and_discards_the_code(tmp_path: Path, state: Path) -> None:
    tmux = TracedTmux()
    (state / "login-sockets").mkdir(mode=0o700)
    socket = str(state / "login-sockets" / "a1b2c3d4e5f6")
    pane: PaneRef | None = None
    code = "example-code; literal"
    root = tmp_path / "path with spaces"
    try:
        pane = tmux.start(
            socket, tmp_path,
            'for n in $(seq 1 30); do echo line; done; printf "%s\\n" "$LOGIN_FOLDER"; '
            'read -r code; test "$code" = "example-code; literal" || exit 1; echo received; sleep 1;',
            {"LOGIN_FOLDER": str(root)}, (),
        )  # fmt: skip
        deadline = time.monotonic() + 3
        while str(root) not in tmux.screen(pane) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert str(root) in tmux.screen(pane)
        assert Path(socket).is_socket()
        history = tmux._run(socket, "display-message", "-p", "-t", pane.pane_id, "#{history_limit} #{history_size}")
        assert history.stdout.strip() == "1 1"
        tmux.commands.clear()
        tmux.send(pane, code)
        assert all(code not in arg for command in tmux.commands for arg in command)
        assert tmux.commands[-1][0] == "clear-history"
        assert tmux._run(socket, "list-buffers").stdout == ""
        deadline = time.monotonic() + 3
        while "received" not in tmux.screen(pane) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert "received" in tmux.screen(pane)
        assert code not in tmux.screen(pane)
        while tmux.running(pane) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not tmux.running(pane)
    finally:
        tmux.stop(socket, pane)
    assert [command[0] for command in tmux.commands[-2:]] == ["clear-history", "kill-server"]
    assert tmux.server_id(socket) is None
    assert not Path(socket).exists()


def test_startup_ends_login_servers_an_earlier_run_left_and_only_those(
    make_app: Callable[..., FastAPI], state: Path,
) -> None:  # fmt: skip
    tmux = LoginTmux()
    folder = state / "state" / "login-sockets"
    folder.mkdir(parents=True)
    left, outside = str(folder / "0123456789ab"), str(state / "outside")
    try:
        for socket in (left, outside):
            tmux.start(socket, state, "sleep 60", {}, ())
            assert tmux.server_id(socket) is not None
        with TestClient(make_app(state_dir=state / "state")):
            assert tmux.server_id(left) is None
            assert not Path(left).exists()
            assert tmux.server_id(outside) is not None
            assert Path(outside).is_socket()
        assert tmux.server_id(outside) is not None  # nor at shutdown
    finally:
        tmux.stop(outside, None)
        tmux.stop(left, None)
    assert list(folder.iterdir()) == []
