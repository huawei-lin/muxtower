import subprocess
import time
from pathlib import Path
from uuid import uuid4

import pytest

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


def test_login_tmux_keeps_little_history_and_discards_the_code(tmp_path: Path) -> None:
    tmux = TracedTmux()
    if not tmux.installed():
        pytest.skip("tmux is not installed")
    socket = f"mxt-test-login-{uuid4().hex}"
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
