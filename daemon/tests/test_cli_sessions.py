"""`muxtower` and `muxtower attach` show live sessions only: archived ones are history, hidden ones are out of
the lists (a hidden one can still be attached by name)."""

import argparse
import io
from typing import Any

import pytest

from muxtower import __version__
from muxtower.cli import main as cli_main

LIVE = {
    "id": "s1",
    "name": "plan-the-launch",
    "state": "idle",
    "runtime": "claude",
    "source": "tmux",
    "needs_attention": False,
    "tmux_socket": "default",
    "tmux_pane": "%1",
}
SESSIONS = [
    LIVE,
    {**LIVE, "id": "s2", "name": "old-worker", "archived_at": "2026-01-02T03:04:05Z"},
    {
        **LIVE,
        "id": "s3",
        "name": "old-review",
        "archived_at": "2026-01-02T03:04:05Z",
        "interrupted_at": "2026-01-01T00:00:00Z",
    },
    {**LIVE, "id": "s4", "name": "side-pane", "hidden": True},
]


class Daemon:
    url = "http://127.0.0.1:1"
    settings = argparse.Namespace(public_url=None)

    def running(self) -> bool:
        return True

    def request(self, method: str, path: str, body: Any = None) -> Any:
        return {
            "/v1/sessions": SESSIONS,
            "/v1/health": {"version": __version__},
            "/v1/hub": {},
            "/v1/nodes": [],
        }[path]


@pytest.fixture
def attached(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    names: list[str] = []

    def attach(session: dict[str, str]) -> int:
        names.append(session["name"])
        return 0

    monkeypatch.setattr(cli_main, "_attach", attach)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    return names


def test_status_lists_live_sessions_and_one_line_for_the_rest(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main.cmd_status(argparse.Namespace(), Daemon()) == 0  # type: ignore[arg-type]
    out = capsys.readouterr().out
    assert "plan-the-launch" in out
    assert "old-worker" not in out and "old-review" not in out and "side-pane" not in out
    assert "interrupted" not in out  # an archived one is not offered to start again
    assert out.count("2 archived (in the app's Archived), 1 hidden") == 1


def test_attach_picks_from_live_sessions_only(attached: list[str]) -> None:
    assert cli_main.cmd_attach(argparse.Namespace(name=None), Daemon()) == 0  # type: ignore[arg-type]
    assert attached == ["plan-the-launch"]  # the one live session: no picker


def test_attach_never_matches_an_archived_session(capsys: pytest.CaptureFixture[str], attached: list[str]) -> None:
    assert cli_main.cmd_attach(argparse.Namespace(name="old-"), Daemon()) == 1  # type: ignore[arg-type]
    assert attached == [] and "no matching session" in capsys.readouterr().err


def test_attach_opens_a_hidden_session_by_name(attached: list[str]) -> None:
    assert cli_main.cmd_attach(argparse.Namespace(name="side-pane"), Daemon()) == 0  # type: ignore[arg-type]
    assert attached == ["side-pane"]
