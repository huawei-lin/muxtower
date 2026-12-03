"""Under a systemd user service the tmux server starts in a scope of its own, so the sessions outlive the service."""

import subprocess
from pathlib import Path

import pytest

from muxtower.infra import tmux
from muxtower.infra.tmux import TmuxCli, TmuxError, own_scope

USER = "/user.slice/user-1000.slice/user@1000.service/app.slice"


@pytest.mark.parametrize(
    ("group", "scoped"),
    [
        (f"0::{USER}/muxtower.service", True),
        (f"0::{USER}/tmux-spawn-1.scope", False),  # in a terminal: no service to end with
        ("0::/system.slice/muxtower.service", False),  # a system unit: no user manager to ask
        ("0::/", False),  # a container
    ],
)
def test_a_scope_only_for_a_user_service(
    group: str, scoped: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tmux.shutil, "which", lambda *_, **__: "/usr/bin/systemd-run")
    (tmp_path / "cgroup").write_text(group + "\n")
    assert bool(own_scope(tmp_path / "cgroup")) is scoped
    assert own_scope(tmp_path / "none") == []  # macOS
    monkeypatch.setattr(tmux.shutil, "which", lambda *_, **__: None)
    assert own_scope(tmp_path / "cgroup") == []


class Ran(TmuxCli):
    """Records how new-session is run; `running`: a server is there already; `refuse`: systemd-run fails."""

    def __init__(self, running: bool = False, refuse: bool = False) -> None:
        super().__init__()
        self.running, self.refuse, self.how = running, refuse, list[bool]()

    def server_id(self, socket: str) -> str | None:
        return "1:1" if self.running else None

    def _run(
        self, socket: str, *args: str, check: bool = True, stdin: str | None = None, within: list[str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        if args[0] == "new-session":
            self.how.append(bool(within))
            if within and self.refuse:
                raise TmuxError(f"tmux: Command {args} timed out")
        return subprocess.CompletedProcess([], 0, "%1\n", "")


@pytest.mark.parametrize(
    ("cli", "how"),
    [
        (Ran(), [True]),
        (Ran(running=True), [False]),  # the server stays where it is
        (Ran(refuse=True), [True, False]),  # no user bus: as without systemd
    ],
)
def test_only_the_session_that_starts_the_server_is_scoped(
    cli: Ran, how: list[bool], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(tmux, "own_scope", lambda: ["systemd-run"])
    assert cli.new_session("s", "n", "/", ["true"], {"TOKEN": "hush"}, 80, 24).pane_id == "%1"
    assert cli.how == how
    assert "hush" not in caplog.text and ("no systemd scope" in caplog.text) is cli.refuse
