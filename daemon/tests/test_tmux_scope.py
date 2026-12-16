"""Under a systemd user service the tmux server starts in a scope of its own, so the sessions outlive the service."""

import subprocess
import traceback
from pathlib import Path

import pytest

from muxtower.infra import tmux
from muxtower.infra.tmux import TmuxCli, TmuxError, TmuxTimeout, own_scope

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
    cmd = own_scope(tmp_path / "cgroup")
    assert bool(cmd) is scoped
    if scoped:
        assert "--property=OOMPolicy=continue" in cmd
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
                raise TmuxError("Failed to connect to bus")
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
    assert cli.new_session("s", "n", "/", ["true"], {}, 80, 24).pane_id == "%1"
    assert cli.how == how
    assert ("Failed to connect to bus" in caplog.text) is cli.refuse


def test_a_start_that_times_out_is_not_tried_again_and_says_nothing_of_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its error is answered to clients (503) and to agents, and logged."""
    starts = tmp_path / "starts"
    slow = tmp_path / "tmux"
    slow.write_text(f'#!/bin/sh\ncase "$*" in *new-session*) echo x >> {starts}; exec sleep 5;; esac\nexit 1\n')
    slow.chmod(0o755)
    monkeypatch.setattr(tmux, "TIMEOUT_SECONDS", 0.3)
    monkeypatch.setattr(tmux, "own_scope", lambda: ["env"])
    token, prompt = "hush", "a private prompt"  # not on the line that calls: a traceback quotes it
    with pytest.raises(TmuxTimeout) as failed:
        TmuxCli(str(slow)).new_session("s", "n", "/", ["agent", prompt], {"TOKEN": token}, 80, 24)
    said = "".join(traceback.format_exception(failed.value))
    assert str(failed.value) == "tmux new-session: no answer in 0.3 s"
    assert token not in said and prompt not in said
    assert starts.read_text() == "x\n"


def test_launch_env_verifies_both_client_and_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tmux, "_ENV", {"CODEX_HOME": "/login/work"})
    cli = TmuxCli()
    expected = {"CODEX_HOME": "/login/work", "OPENAI_API_KEY": None}
    monkeypatch.setattr(
        cli,
        "_run",
        lambda *_, **__: subprocess.CompletedProcess([], 0, "CODEX_HOME=/login/work\n-OPENAI_API_KEY\n", ""),
    )
    assert cli.launch_env_matches("s", expected)
    monkeypatch.setattr(
        cli, "_run", lambda *_, **__: subprocess.CompletedProcess([], 0, "CODEX_HOME=/login/other\n", "")
    )
    assert not cli.launch_env_matches("s", expected)
    monkeypatch.setattr(cli, "_run", lambda *_, **__: subprocess.CompletedProcess([], 1, "", "no server running"))
    assert cli.launch_env_matches("s", expected)
    assert not cli.launch_env_matches("s", {**expected, "OPENAI_API_KEY": "synthetic"})
