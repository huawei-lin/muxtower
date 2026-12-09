"""Continue in terminal never loses a session: its start is checked on its machine before anything is archived,
its archived entry is kept before the Claude account archives it, and a start that fails (or a daemon that stops
in the middle) leaves it archived and kept, readable, with why and a Retry. Remote Control is a fake, the pane a
fake tmux, the machine's answer faked per test (`Where`). Made-up sessions and folders."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.continuing.models import ContinueStep
from muxtower.continuing.ports import Place
from muxtower.sessions.models import ConversationItemKind
from tests.fakes import FakeTmux
from tests.rc_fakes import FakeRemoteControl, assistant, session, user
from tests.test_continue_terminal import AGENT, _app, _archives, _client, _panes, _port


def _talked(port: FakeRemoteControl) -> FakeRemoteControl:
    port.events["cse_desk"] = [user(1, "Plan the launch for acme"), assistant(2, {"type": "text", "text": "Done."})]
    return port


def _kept(app: FastAPI) -> bool:
    return app.state.directory.archive_store.record("cse_desk") is not None


def _texts(app: FastAPI) -> list[str]:
    items = app.state.directory.conversation("cse_desk", 0, 100).items
    return [i.text or "" for i in items]


# --- checked before anything is archived ------------------------------------------------------------


@pytest.mark.parametrize(
    "unready",
    [
        "its folder /work/gone is not there",
        "claude is not installed here (not on the PATH tmux runs agents with)",
        "the conversation transcript is missing from the current Default login folder",
    ],
)
def test_a_start_that_would_fail_there_is_refused_and_nothing_changes(tmp_path: Path, unready: str) -> None:
    port = _port()
    app, where = _app(tmp_path, port)
    where.unready = unready
    client = _client(app)
    said = f"It would not start on build-box: {unready}"
    checked = client.get("/v1/sessions/cse_desk/continue").json()
    assert checked["step"] == "blocked" and checked["reason"] == said
    refused = client.post("/v1/sessions/cse_desk/continue", json={"wait_for_app": True})
    assert refused.status_code == 409 and refused.json()["detail"] == said
    assert _archives(port) == [] and not _kept(app) and app.state.continuer.store.get("cse_desk") is None
    assert "cse_desk" in {s.id for s in app.state.directory.list() if not s.archived_at}


def test_a_node_too_old_to_check_the_start_is_refused_not_archived_on_hope(tmp_path: Path) -> None:
    port = _port()
    app, where = _app(tmp_path, port)
    where.checked = False  # it answers `claude_conversation` without `checked`
    refused = _client(app).post("/v1/sessions/cse_desk/continue")
    assert refused.status_code == 409
    assert refused.json()["detail"] == (
        "build-box cannot check that it would start there before it is archived: update muxtower there first"
    )
    assert _archives(port) == [] and not _kept(app)


def test_an_older_node_s_answer_reads_as_unchecked() -> None:
    old = {"agent_id": AGENT, "cwd": "/work/shop", "transcript": True, "live": False, "holder": None}
    assert Place.of(old).checked is False and Place.of(old).unready is None
    now = Place(AGENT, "/work/shop", True, False, checked=True, unready="no tmux")
    assert Place.of(now.as_json()) == now


def test_the_start_is_checked_again_after_the_archive_in_its_folder(tmp_path: Path) -> None:
    port, tmux = _port(), FakeTmux()
    app, where = _app(tmp_path, port, tmux)
    original = where.__call__

    def gone_after_archive(node: str | None, remote_id: str | None, agent: str | None, cwd: str | None) -> Place:
        if agent is not None:
            where.unready = f"its folder {cwd} is not there"
        return original(node, remote_id, agent, cwd)

    app.state.continuer.look = gone_after_archive
    failed = _client(app).post("/v1/sessions/cse_desk/continue").json()
    assert failed["step"] == "failed" and failed["retry"]
    assert failed["reason"].endswith(f"its folder {where.place.cwd} is not there")
    assert where.folders[-1] == where.place.cwd and _panes(tmux) == [] and _kept(app)


# --- the Claude app has it open ---------------------------------------------------------------------


def test_while_the_claude_app_has_it_open_it_says_so_first_and_waits_only_when_asked(tmp_path: Path) -> None:
    port = _port()
    app, where = _app(tmp_path, port)
    where.place = Place(AGENT, where.place.cwd, True, True, "claude-desktop")
    client = _client(app)
    checked = client.get("/v1/sessions/cse_desk/continue").json()
    assert checked["step"] == "ready" and checked["app_open"] == (
        "The Claude app on build-box has this conversation open: close it there first. Or archive it now and "
        "muxtower waits up to 90 s for the app to let go."
    )
    assert client.post("/v1/sessions/cse_desk/continue").status_code == 409
    assert _archives(port) == []


def test_the_wait_for_the_app_goes_on_while_it_holds_the_conversation(tmp_path: Path) -> None:
    port, tmux = _port(), FakeTmux()
    app, where = _app(tmp_path, port, tmux)
    where.live_after_close = 45  # past the 20 s it once waited
    done = _client(app).post("/v1/sessions/cse_desk/continue", json={"wait_for_app": True}).json()
    assert done["step"] == "done" and len(_panes(tmux)) == 1


# --- a start that fails after the archive -----------------------------------------------------------


def test_a_failed_start_keeps_it_archived_readable_with_why_and_a_retry(tmp_path: Path) -> None:
    port, tmux = _talked(_port()), FakeTmux()
    app, where = _app(tmp_path, port, tmux)
    app.state.remote_control.tick()
    where.live_after_close = 10_000  # the app never lets go
    client = _client(app)

    failed = client.post("/v1/sessions/cse_desk/continue").json()

    assert failed["step"] == "failed" and failed["retry"] and len(_archives(port)) == 1
    app.state.remote_control.tick()  # Remote Control no longer lists it
    archived = app.state.directory.get("cse_desk")
    assert archived.archived_at is not None and archived.name == "Plan the launch"
    assert archived.capabilities.conversation and archived.capabilities.continue_terminal
    listed = {s.id: s for s in app.state.directory.list()}
    assert listed["cse_desk"].archived_at and listed["cse_desk"].capabilities.continue_terminal
    texts = _texts(app)
    assert texts[0] == "Plan the launch for acme" and "Done." in texts
    note = app.state.directory.conversation("cse_desk", 0, 100).items[-1]
    assert note.kind == ConversationItemKind.RESULT and note.text.startswith("Continue in terminal did not finish.")
    assert "the Claude app on build-box still has it open" in note.text
    assert "muxtower cannot unarchive it there" in note.text
    assert client.get("/v1/sessions/cse_desk/continue").json() == failed  # Retry, as the dialog shows it

    where.live_after_close = 0  # the app let go: Retry starts it, without a second archive
    done = client.post("/v1/sessions/cse_desk/continue").json()
    assert done["step"] == "done" and len(_archives(port)) == 1 and len(_panes(tmux)) == 1
    assert not _kept(app)
    assert app.state.directory.get("cse_desk").id == done["session_id"]
    ids = [s.id for s in app.state.directory.list()]
    assert done["session_id"] in ids and "cse_desk" not in ids


def test_a_refused_archive_changes_nothing_and_keeps_no_entry(tmp_path: Path) -> None:
    port = _port()
    app, _ = _app(tmp_path, port)

    def refused(session_id: str) -> None:
        from muxtower.errors import Unavailable

        raise Unavailable("Remote Control answered HTTP 500")

    port.archive_session = refused  # type: ignore[method-assign]
    assert _client(app).post("/v1/sessions/cse_desk/continue").json()["step"] == "failed"
    assert not _kept(app)
    app.state.remote_control.tick()
    assert "cse_desk" in {s.id for s in app.state.directory.list() if not s.archived_at}


# --- a daemon stopped in the middle -----------------------------------------------------------------


class Stop(Exception):
    """The daemon stopping at that point (nothing after it runs)."""


def _stopped(app: FastAPI) -> None:
    with pytest.raises(Stop):
        app.state.continuer.run("cse_desk", "phone")


def test_stopped_after_it_was_kept_before_the_archive_leaves_it_untouched(tmp_path: Path) -> None:
    port = _port()
    app, _ = _app(tmp_path, port)

    def stop(session_id: str) -> None:
        raise Stop

    port.archive_session = stop  # type: ignore[method-assign]
    _stopped(app)
    assert _kept(app) and app.state.continuer.store.get("cse_desk").step == ContinueStep.CLOSING
    app.state.continuer.recover()
    assert not _kept(app)
    job = app.state.continuer.store.get("cse_desk")
    assert job.step == ContinueStep.FAILED and not job.closed
    app.state.remote_control.tick()
    assert "cse_desk" in {s.id for s in app.state.directory.list() if not s.archived_at}


def test_stopped_after_the_archive_leaves_it_archived_and_kept_with_a_retry(tmp_path: Path) -> None:
    port, tmux = _port(), FakeTmux()
    app, _ = _app(tmp_path, port, tmux)
    archive = port.archive_session

    def archived_then_stop(session_id: str) -> None:
        archive(session_id)
        raise Stop

    port.archive_session = archived_then_stop  # type: ignore[method-assign]
    _stopped(app)
    app.state.continuer.recover()
    job = app.state.continuer.store.get("cse_desk")
    assert job.step == ContinueStep.FAILED and job.closed and _kept(app)
    assert "muxtower stopped while it was being continued" in _texts(app)[-1]
    assert app.state.directory.get("cse_desk").capabilities.continue_terminal
    port.archive_session = archive  # type: ignore[method-assign]
    done = _client(app).post("/v1/sessions/cse_desk/continue").json()  # Retry
    assert done["step"] == "done" and len(_archives(port)) == 1 and len(_panes(tmux)) == 1 and not _kept(app)


def test_stopped_while_starting_leaves_it_archived_and_kept_with_a_retry(tmp_path: Path) -> None:
    port, tmux = _port(), FakeTmux()
    app, _ = _app(tmp_path, port, tmux)
    create = app.state.launcher.create

    def stop(request: object, **context: object) -> None:
        raise Stop

    app.state.launcher.create = stop
    _stopped(app)
    assert app.state.continuer.store.get("cse_desk").step == ContinueStep.STARTING and _kept(app)
    app.state.continuer.recover()
    job = app.state.continuer.store.get("cse_desk")
    assert job.step == ContinueStep.FAILED and job.closed and _kept(app)
    app.state.launcher.create = create
    assert _client(app).post("/v1/sessions/cse_desk/continue").json()["step"] == "done"
    assert len(_archives(port)) == 1 and not _kept(app)


def test_stopped_once_it_ran_lets_its_entry_go(tmp_path: Path) -> None:
    app, _ = _app(tmp_path, _port())
    done = _client(app).post("/v1/sessions/cse_desk/continue").json()
    view = app.state.directory.get(done["session_id"]).model_copy(update={"id": "cse_desk"})
    app.state.directory.archive_store.keep(view, None, [])  # as if it stopped before letting it go
    app.state.continuer.recover()
    assert not _kept(app) and app.state.continuer.store.get("cse_desk").step == ContinueStep.DONE


# --- the start checked on its machine --------------------------------------------------------------


def test_the_session_service_checks_a_resume_without_starting_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # a made-up Default login folder, never the real one
    tmux = FakeTmux()
    app, where = _app(tmp_path, _port(), tmux)
    local = app.state.directory.local
    assert local.preflight_resume("claude-code", str(where.place.cwd), AGENT) == (
        "the conversation transcript is missing from the current Default login folder"
    )
    projects = tmp_path / "home" / ".claude" / "projects" / "-work-shop"
    projects.mkdir(parents=True)
    (projects / f"{AGENT}.jsonl").write_text('{"type": "user", "uuid": "u1"}\n')
    assert local.preflight_resume("claude-code", str(where.place.cwd), AGENT) is None
    assert local.preflight_resume("claude-code", str(tmp_path / "gone"), AGENT) == (
        f"its folder {tmp_path / 'gone'} is not there"
    )
    tmux.missing = {"claude"}
    assert "claude is not installed here" in str(local.preflight_resume("claude-code", str(where.place.cwd), AGENT))
    assert _panes(tmux) == []


# --- one lost before its entry was kept (the owner restores it) ---------------------------------------


def _lost(tmp_path: Path) -> tuple[FastAPI, FakeRemoteControl, TestClient]:
    """A run as an earlier muxtower left it: closed on the Claude account, its start failed, nothing kept."""
    port = _talked(_port())
    app, where = _app(tmp_path, port)
    app.state.remote_control.tick()
    where.live_after_close = 10_000
    client = _client(app)
    assert client.post("/v1/sessions/cse_desk/continue").json()["retry"]
    app.state.directory.archive_store.delete("cse_desk")
    port.details["cse_desk"] = {**_desk(), "status": "archived"}  # Remote Control still has it, archived
    app.state.remote_control.tick()
    assert app.state.directory.find("cse_desk") is None  # gone, as it was
    where.live_after_close = 0
    return app, port, client


def _desk() -> dict[str, object]:
    return session("cse_desk", title="Plan the launch", tags=["remote-control-sdk"])


def test_the_owner_restores_a_session_an_earlier_failed_continue_lost(tmp_path: Path) -> None:
    app, port, client = _lost(tmp_path)
    restored = client.post("/v1/continued/restore", json={"remote_id": None}).json()
    assert restored == {"session_ids": ["cse_desk"]}
    view = app.state.directory.get("cse_desk")
    assert view.archived_at and view.name == "Plan the launch" and view.capabilities.continue_terminal
    texts = _texts(app)
    assert texts[0] == "Plan the launch for acme" and "(Restored under Archived.)" in texts[-1]
    assert client.post("/v1/continued/restore", json={}).json() == {"session_ids": []}  # once
    done = client.post("/v1/sessions/cse_desk/continue").json()  # its Retry
    assert done["step"] == "done" and len(_archives(port)) == 1


def test_restore_leaves_one_active_again_and_says_an_unknown_one(tmp_path: Path) -> None:
    app, port, client = _lost(tmp_path)
    port.sessions.append(_desk())  # written to in the Claude app: active again
    app.state.remote_control.tick()
    assert client.post("/v1/continued/restore", json={}).json() == {"session_ids": []}
    assert client.post("/v1/continued/restore", json={"remote_id": "cse_none"}).status_code == 404


def test_the_cli_asks_the_running_daemon_and_says_what_it_kept(capsys: pytest.CaptureFixture[str]) -> None:
    import argparse
    from typing import Any

    from muxtower.cli.main import cmd_restore_continued

    class Daemon:
        sent: list[tuple[str, str, Any]] = []

        def request(self, method: str, path: str, body: Any = None) -> Any:
            self.sent.append((method, path, body))
            return {"session_ids": ["cse_desk"]}

    daemon = Daemon()
    assert cmd_restore_continued(argparse.Namespace(session_id=None), daemon) == 0  # type: ignore[arg-type]
    assert daemon.sent == [("POST", "/v1/continued/restore", {"remote_id": None})]
    assert "kept under Archived again: cse_desk" in capsys.readouterr().out


def test_an_entry_a_poll_took_back_before_the_archive_landed_is_kept_again(tmp_path: Path) -> None:
    port = _talked(_port())
    app, where = _app(tmp_path, port)
    where.live_after_close = 10_000
    archive = port.archive_session

    def revived_then_archived(session_id: str) -> None:
        app.state.directory.archive_store.delete(session_id)  # as `revive` does for one used since it was kept
        archive(session_id)

    port.archive_session = revived_then_archived  # type: ignore[method-assign]
    assert _client(app).post("/v1/sessions/cse_desk/continue").json()["retry"]
    assert _kept(app) and "did not finish" in _texts(app)[-1]
