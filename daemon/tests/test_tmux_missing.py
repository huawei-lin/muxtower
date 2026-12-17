"""Missing tmux said up front (`infra/requirements.py`): the install command for this machine, in `muxtower
serve`'s and `pair`'s warning, and in the error of a session that cannot start."""

import argparse
from typing import Any

import pytest
from fastapi.testclient import TestClient

from muxtower.cli import pair
from muxtower.infra.requirements import install_hint, tmux_missing
from tests.fakes import FakeTmux


@pytest.mark.parametrize(
    ("platform", "managers", "command"),
    [
        ("darwin", {"brew"}, "brew install tmux"),
        ("darwin", set(), "install Homebrew (https://brew.sh), then brew install tmux"),
        ("linux", {"apt-get"}, "sudo apt install tmux"),
        ("linux", {"dnf"}, "sudo dnf install tmux"),
        ("linux", {"pacman"}, "sudo pacman -S tmux"),
        ("linux", {"apk"}, "sudo apk add tmux"),
        ("linux", {"zypper"}, "sudo zypper install tmux"),
        ("linux", {"brew"}, "brew install tmux"),  # Homebrew on Linux (the tap's formula)
        ("linux", {"apt-get", "brew"}, "sudo apt install tmux"),  # the system's own manager first
        ("freebsd", set(), "install tmux with your system's package manager"),
    ],
)
def test_the_command_fits_the_platform_and_its_package_manager(platform: str, managers: set[str], command: str) -> None:
    assert install_hint(platform, lambda name: f"/usr/bin/{name}" if name in managers else None) == command


def test_nothing_is_said_when_tmux_is_there() -> None:
    assert tmux_missing(True) is None
    said = tmux_missing(False, "linux", lambda name: "/usr/bin/apt-get" if name == "apt-get" else None)
    assert said == "tmux is not installed: sessions can't start here. Install it: sudo apt install tmux"


def test_a_start_refuses_with_it(client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Any) -> None:
    tmux.missing = {"tmux"}
    started = client.post("/v1/sessions", headers=auth, json={"runtime": "claude", "cwd": str(tmp_path)})
    assert (
        started.status_code == 409 and "tmux is not installed: sessions can't start here. Install it: " in started.text
    )


def test_pair_warns_first_when_tmux_is_not_on_the_path(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    daemon = _Daemon()
    args = argparse.Namespace(join=None, leave=False, revoke=None)
    monkeypatch.setattr(pair.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError):
        pair.cmd_pair(args, daemon)  # type: ignore[arg-type]
    assert capsys.readouterr().err.startswith("warning: tmux is not installed: sessions can't start here. Install it: ")
    monkeypatch.setattr(pair.shutil, "which", lambda name: f"/usr/bin/{name}")
    with pytest.raises(RuntimeError):
        pair.cmd_pair(args, daemon)  # type: ignore[arg-type]
    assert capsys.readouterr().err == ""


class _Daemon:
    def ensure_running(self) -> None:
        pass

    def request(self, method: str, path: str, body: Any = None) -> Any:
        raise RuntimeError("stop here")  # the code itself: not this test's
