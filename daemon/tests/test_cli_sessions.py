"""`muxtower` and `muxtower attach` show listed sessions only (`Session.listing`): archived ones are history,
hidden ones are out of the lists (a hidden one can still be attached by name)."""

import argparse
import io
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from muxtower import __version__
from muxtower.cli import main as cli_main
from muxtower.config import load_settings
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import Capabilities, Listing, Session, StateSource
from muxtower.sessions.ports import SessionSource

AT = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
TMUX = Capabilities(screen=True, conversation=True, keys=[], resize=True, terminate=True, rename=True)


def session(id: str, name: str, **marks: Any) -> Session:
    return Session(
        id=id, name=name, runtime="claude", cwd="/work/acme", source=SessionSource.LAUNCHED,
        capabilities=TMUX, state=AgentState.IDLE, state_source=StateSource.DEFAULT, matched_rule=None,
        needs_attention=False, pending=None, last_message=None, auto_approve=False, can_auto_approve=False,
        created_at=AT, updated_at=AT, tmux_socket="default", tmux_pane="%1", **marks,
    )  # fmt: skip


SESSIONS = [
    session("s1", "plan-the-launch"),
    session("s2", "old-worker", archived_at=AT),
    session("s3", "old-review", archived_at=AT, interrupted_at=AT),
    session("s4", "side-pane", hidden=True),
]


class Daemon:
    url = "http://127.0.0.1:1"
    settings = load_settings(config_file=Path("/nonexistent/muxtower.toml"), env={})
    version = __version__
    sessions = SESSIONS
    nodes: list[dict[str, Any]] = []

    def running(self) -> bool:
        return True

    def request(self, method: str, path: str, body: Any = None) -> Any:
        return {
            "/v1/sessions": [s.model_dump(mode="json") for s in self.sessions],
            "/v1/health": {"version": self.version}, "/v1/hub": {}, "/v1/nodes": self.nodes,
        }[path]  # fmt: skip


@pytest.fixture
def attached(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    names: list[str] = []

    def attach(session: Session) -> int:
        names.append(session.name)
        return 0

    monkeypatch.setattr(cli_main, "_attach", attach)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    return names


def test_a_session_is_listed_hidden_or_archived() -> None:
    assert [s.listing for s in SESSIONS] == [Listing.LISTED, Listing.ARCHIVED, Listing.ARCHIVED, Listing.HIDDEN]
    assert session("s5", "both", archived_at=AT, hidden=True).listing is Listing.ARCHIVED


def test_status_lists_live_sessions_and_one_line_for_the_rest(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main.cmd_status(argparse.Namespace(), Daemon()) == 0
    out = capsys.readouterr().out
    assert "plan-the-launch" in out
    assert "old-worker" not in out and "old-review" not in out and "side-pane" not in out
    assert "interrupted" not in out  # an archived one is not offered to start again
    assert out.count("2 archived (in the app's Archived), 1 hidden") == 1


def test_status_counts_a_nodes_archived_sessions_apart(capsys: pytest.CaptureFixture[str]) -> None:
    daemon = Daemon()
    daemon.nodes = [
        {"name": "build-box", "online": True, "sessions": 28, "archived": 204},
        {"name": "acme-mini", "online": False, "sessions": 3, "archived": 0},
        {"name": "old-node", "online": True, "sessions": 7},  # a hub before `archived`: the count as given
    ]
    assert cli_main.cmd_status(argparse.Namespace(), daemon) == 0
    out = capsys.readouterr().out
    assert "node build-box: online, 28 sessions, 204 archived" in out
    assert "node acme-mini: offline, 3 sessions\n" in out and "node old-node: online, 7 sessions\n" in out


def test_attach_picks_from_live_sessions_only(attached: list[str]) -> None:
    assert cli_main.cmd_attach(argparse.Namespace(name=None), Daemon()) == 0
    assert attached == ["plan-the-launch"]  # the one live session: no picker


def test_attach_never_matches_an_archived_session(capsys: pytest.CaptureFixture[str], attached: list[str]) -> None:
    assert cli_main.cmd_attach(argparse.Namespace(name="old-"), Daemon()) == 1
    assert attached == [] and "no matching session" in capsys.readouterr().err


def test_attach_opens_a_hidden_session_by_name(attached: list[str]) -> None:
    assert cli_main.cmd_attach(argparse.Namespace(name="side-pane"), Daemon()) == 0
    assert attached == ["side-pane"]


class OlderDaemon(Daemon):
    """Still running the version before an upgrade: its sessions lack a field this CLI requires."""

    version = "0.0.1"

    def request(self, method: str, path: str, body: Any = None) -> Any:
        if path == "/v1/sessions":
            return [{k: v for k, v in s.items() if k != "can_auto_approve"} for s in super().request(method, path)]
        return super().request(method, path, body)


@pytest.mark.parametrize("command", [[], ["attach"]], ids=["status", "attach"])
def test_a_daemon_of_another_version_is_named_not_a_traceback(
    command: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], attached: list[str]
) -> None:
    monkeypatch.setattr(cli_main, "load_settings", lambda: Daemon.settings)
    monkeypatch.setattr(cli_main, "LocalDaemon", lambda _: OlderDaemon())
    with pytest.raises(SystemExit) as done:
        cli_main.main(command)
    assert done.value.code == 1 and attached == []
    err = capsys.readouterr().err
    assert err.strip() == (
        f"muxtower: cannot read the daemon's sessions: the daemon runs muxtower 0.0.1, this command {__version__}; "
        "restart the daemon"
    )
