from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests import screens
from tests.fakes import FakeTmux


def test_create_list_rename_terminate(client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path) -> None:
    res = client.post(
        "/v1/sessions", json={"runtime": "claude-code", "cwd": str(tmp_path), "name": "api"}, headers=auth
    )
    session_id = res.json()["id"]
    assert [s["name"] for s in client.get("/v1/sessions", headers=auth).json()] == ["api"]

    renamed = client.patch(f"/v1/sessions/{session_id}", json={"name": "backend"}, headers=auth)
    assert renamed.json()["name"] == "backend"
    # Ending a live session archives it: ended, its history kept (nothing ends without it).
    assert client.delete(f"/v1/sessions/{session_id}", headers=auth).status_code == 204
    listed = client.get("/v1/sessions", headers=auth).json()
    assert [s["id"] for s in listed if not s["archived_at"]] == [] and tmux.panes == {}
    assert [s["id"] for s in listed if s["archived_at"]] == [session_id]
    # Deleting it then removes muxtower's copy.
    assert client.delete(f"/v1/sessions/{session_id}", headers=auth).status_code == 204
    assert client.get("/v1/sessions", headers=auth).json() == []


def test_create_rejects_unknown_runtime_and_bad_cwd(client: TestClient, auth: dict[str, str], tmp_path: Path) -> None:
    assert client.post("/v1/sessions", json={"runtime": "vim", "cwd": str(tmp_path)}, headers=auth).status_code == 400
    regular_file = tmp_path / "not-a-dir"
    regular_file.write_text("hi")
    assert (
        client.post("/v1/sessions", json={"runtime": "claude", "cwd": str(regular_file)}, headers=auth).status_code
        == 400
    )
    assert (
        client.post(
            "/v1/sessions",
            json={"runtime": "claude", "cwd": str(regular_file / "nested"), "create_cwd": True},
            headers=auth,
        ).status_code
        == 400
    )
    missing = client.post("/v1/sessions", json={"runtime": "claude", "cwd": str(tmp_path / "missing")}, headers=auth)
    assert missing.status_code == 409
    assert missing.json()["code"] == "directory_missing"
    assert not (tmp_path / "missing").exists()


def test_create_missing_directory_when_confirmed_across_runtimes(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for runtime in sorted(app.state.sessions.runtimes):
        target = tmp_path / runtime / "nested" / "workspace"
        first = client.post("/v1/sessions", json={"runtime": runtime, "cwd": str(target)}, headers=auth)
        assert first.status_code == 409
        assert first.json()["code"] == "directory_missing"
        assert str(target) in first.json()["detail"]
        assert not target.exists()

        # Invalid options must not create a directory on disk.
        bad = client.post(
            "/v1/sessions",
            json={"runtime": runtime, "cwd": str(target), "create_cwd": True, "permission_mode": "no-such-mode"},
            headers=auth,
        )
        assert bad.status_code == 400
        assert not target.exists()

        created = client.post(
            "/v1/sessions", json={"runtime": runtime, "cwd": str(target), "create_cwd": True}, headers=auth
        )
        assert created.status_code == 201
        assert target.is_dir()
        assert created.json()["cwd"] == str(target)

    # A filesystem error while creating returns a plain 409 (no directory_missing loop).
    def deny(*_args: object, **_kwargs: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("os.makedirs", deny)
    denied = client.post(
        "/v1/sessions",
        json={"runtime": "claude-code", "cwd": str(tmp_path / "denied"), "create_cwd": True},
        headers=auth,
    )
    assert denied.status_code == 409
    assert denied.json().get("code") is None
    assert "cannot create directory" in denied.json()["detail"]


def test_an_agent_that_is_not_installed_is_not_started(
    client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    tmux.missing.add("claude")
    res = client.post("/v1/sessions", json={"runtime": "claude", "cwd": str(tmp_path)}, headers=auth)
    assert res.status_code == 409 and "claude is not installed" in res.json()["detail"]
    tmux.missing.add("tmux")  # a Mac without tmux: said as plainly, not a failure of tmux itself
    res = client.post("/v1/sessions", json={"runtime": "claude", "cwd": str(tmp_path)}, headers=auth)
    assert res.status_code == 409 and "tmux is not installed" in res.json()["detail"]
    assert tmux.panes == {}


def test_monitor_adopts_agents_and_reaps_gone_panes(app: FastAPI, client: TestClient, auth: dict[str, str],
                                                    tmux: FakeTmux) -> None:  # fmt: skip
    pane = tmux.add_pane("default", "work", "claude")
    tmux.add_pane("default", "editor", "vim")
    pane.screen = screens.QUESTION
    result = app.state.monitor.tick()
    sessions = client.get("/v1/sessions", headers=auth).json()
    assert [s["name"] for s in sessions] == ["work"]
    assert sessions[0]["source"] == "adopted" and sessions[0]["state"] == "needs_answer"
    assert result.attention == [sessions[0]["id"]]

    # Adopted sessions are never killed by muxtower.
    assert client.delete(f"/v1/sessions/{sessions[0]['id']}", headers=auth).status_code == 409
    del tmux.panes[("default", pane.info.pane_id)]
    app.state.monitor.tick()
    assert client.get("/v1/sessions", headers=auth).json() == []


def test_input_validation(app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    app.state.monitor.tick()
    sid = client.get("/v1/sessions", headers=auth).json()[0]["id"]
    assert client.post(f"/v1/sessions/{sid}/input", json={"text": "hi", "enter": True}, headers=auth).status_code == 204
    assert client.post(f"/v1/sessions/{sid}/input", json={"key": "C-c"}, headers=auth).status_code == 204
    assert client.post(f"/v1/sessions/{sid}/input", json={"key": "C-u"}, headers=auth).status_code == 204
    assert client.post(f"/v1/sessions/{sid}/input", json={"key": "; rm -rf /"}, headers=auth).status_code == 422
    assert client.post(f"/v1/sessions/{sid}/input", json={}, headers=auth).status_code == 422
    assert pane.sent == [("text", "hi"), ("key", "Enter"), ("key", "C-c"), ("key", "C-u")]


def test_auto_approve_needs_a_capable_runtime(app: FastAPI, client: TestClient, auth: dict[str, str],
                                              tmux: FakeTmux) -> None:  # fmt: skip
    tmux.add_pane("default", "a", "claude")
    tmux.add_pane("default", "b", "opencode")
    app.state.monitor.tick()
    by_name = {s["name"]: s for s in client.get("/v1/sessions", headers=auth).json()}
    assert client.patch(f"/v1/sessions/{by_name['a']['id']}", json={"auto_approve": True}, headers=auth).json()[
        "auto_approve"
    ]
    assert (
        client.patch(f"/v1/sessions/{by_name['b']['id']}", json={"auto_approve": True}, headers=auth).status_code == 400
    )


def test_unnamed_tmux_sessions_are_named_after_their_directory(app: FastAPI, client: TestClient, auth: dict[str, str],
                                                               tmux: FakeTmux) -> None:  # fmt: skip
    tmux.add_pane("default", "0", "claude", cwd="/home/me/code/api")
    tmux.add_pane("default", "work", "claude", cwd="/home/me/code/web")
    app.state.monitor.tick()
    names = sorted(s["name"] for s in client.get("/v1/sessions", headers=auth).json())
    assert names == ["api", "work"]


def test_renamed_tmux_session_is_still_the_same_session(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    from dataclasses import replace

    pane = tmux.add_pane("default", "0", "claude", cwd="/srv/app")
    app.state.monitor.tick()
    before = client.get("/v1/sessions", headers=auth).json()[0]["id"]
    pane.info = replace(pane.info, session_name="renamed")
    app.state.monitor.tick()
    assert [s["id"] for s in client.get("/v1/sessions", headers=auth).json()] == [before]


def test_resize_keeps_room_for_dialogs_and_release_gives_it_back(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    app.state.monitor.tick()
    sid = client.get("/v1/sessions", headers=auth).json()[0]["id"]
    assert client.post(f"/v1/sessions/{sid}/resize", json={"cols": 46, "rows": 6}, headers=auth).status_code == 204
    assert client.post(f"/v1/sessions/{sid}/resize/release", headers=auth).status_code == 204
    assert pane.sent == [("resize", "46x40"), ("release", "")]


def test_one_server_under_two_socket_names_is_adopted_once(make_app, tmux: FakeTmux) -> None:  # type: ignore[no-untyped-def]
    from dataclasses import replace

    app = make_app(adopt_sockets=["default", "legacy"])
    client = TestClient(app)
    _, token = app.state.tokens.create("p2")
    auth = {"Authorization": f"Bearer {token}"}
    a = tmux.add_pane("default", "work", "claude")
    b = tmux.add_pane("legacy", "work", "claude")
    a.info = replace(a.info, pane_id="%7", server="same-server")
    b.info = replace(b.info, pane_id="%7", server="same-server")
    app.state.monitor.tick()
    assert len(client.get("/v1/sessions", headers=auth).json()) == 1


def test_last_activity_survives_a_restart(app: FastAPI) -> None:
    import time as _time
    from datetime import UTC, datetime

    from muxtower.runtimes.models import AgentState
    from muxtower.sessions.live import HookState
    from muxtower.sessions.models import CreateSession

    sessions = app.state.sessions
    created = sessions.create(CreateSession(runtime="claude", cwd="/tmp"))  # noqa: S108
    hook = HookState(AgentState.IDLE, at=_time.monotonic() - 3600, last_message="done")
    # The hook age drives state expiry. The separate activity time includes daemon downtime.
    at = datetime(2024, 1, 1, tzinfo=UTC)
    with sessions.repo.db.connect() as conn:
        conn.execute("UPDATE sessions SET created_at = ? WHERE id = ?", ("2023-12-31T23:00:00+00:00", created.id))
    sessions.repo.save_hook_state(created.id, hook.dump(), at)
    sessions.live.clear()  # as after a restart
    restored = sessions.get(created.id)
    assert restored.updated_at == at
    assert restored.last_message == "done"


def test_codex_gets_a_pause_between_text_and_its_enter(app: FastAPI, client: TestClient, auth: dict[str, str],
                                                       tmux: FakeTmux, monkeypatch) -> None:  # type: ignore[no-untyped-def]  # fmt: skip
    pane = tmux.add_pane("default", "work", "codex")
    app.state.monitor.tick()
    sid = client.get("/v1/sessions", headers=auth).json()[0]["id"]
    pauses: list[float] = []
    monkeypatch.setattr("muxtower.terminal.service.time.sleep", pauses.append)
    assert client.post(f"/v1/sessions/{sid}/input", json={"text": "hi", "enter": True}, headers=auth).status_code == 204
    assert pane.sent == [("text", "hi"), ("key", "Enter")] and pauses == [0.15]


def test_a_long_or_multi_line_message_is_pasted_not_typed(app: FastAPI, client: TestClient, auth: dict[str, str],
                                                          tmux: FakeTmux, monkeypatch) -> None:  # type: ignore[no-untyped-def]  # fmt: skip
    pane = tmux.add_pane("default", "work", "claude")
    app.state.monitor.tick()
    sid = client.get("/v1/sessions", headers=auth).json()[0]["id"]
    pauses: list[float] = []
    monkeypatch.setattr("muxtower.terminal.service.time.sleep", pauses.append)
    transcript = "\n".join(f"[11:{i:02d}] Them: line {i} of the call" for i in range(57))  # ~2 KB, 57 lines
    for text in (transcript, "x" * 500):
        assert (
            client.post(f"/v1/sessions/{sid}/input", json={"text": text, "enter": True}, headers=auth).status_code
            == 204
        )
    assert pane.sent == [("paste", transcript), ("key", "Enter"), ("paste", "x" * 500), ("key", "Enter")]
    assert pauses == [0.3, 0.3]  # the paste lands before the Enter that sends it


@pytest.mark.parametrize("binary", ["claude", "codex", "agy", "opencode"])
def test_non_ascii_and_control_text_is_pasted_not_typed(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, binary: str
) -> None:
    """Short messages with non-ASCII (e.g. U+201C curly quote, U+2018, U+00B5, CJK) or control bytes go as
    bracketed paste so TUIs never interpret them as Option/Alt/control shortcuts; printable ASCII stays typed."""
    pane = tmux.add_pane("default", "work", binary)
    app.state.monitor.tick()
    sid = client.get("/v1/sessions", headers=auth).json()[0]["id"]
    pauses: list[float] = []
    monkeypatch.setattr("muxtower.terminal.service.time.sleep", pauses.append)

    curly = "fix “quoted” and ‘single’ and µ values"
    tabbed = "col1\tcol2"
    plain = 'say "hello"'
    slash = "/model"
    for text in (curly, tabbed, plain, slash):
        assert (
            client.post(f"/v1/sessions/{sid}/input", json={"text": text, "enter": True}, headers=auth).status_code
            == 204
        )
    assert pane.sent == [
        ("paste", curly),
        ("key", "Enter"),
        ("paste", tabbed),
        ("key", "Enter"),
        ("text", plain),
        ("key", "Enter"),
        ("text", slash),
        ("key", "Enter"),
    ]
    assert pauses[:2] == [0.3, 0.3]
    # Empty text with enter=True still presses Enter without pasting.
    pane.sent.clear()
    assert client.post(f"/v1/sessions/{sid}/input", json={"text": "", "enter": True}, headers=auth).status_code == 204
    assert pane.sent == [("key", "Enter")]


def test_words_sent_while_a_claude_dialog_shows_are_held_and_go_in_once_it_has_gone(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.PERMISSION
    app.state.monitor.tick()
    sid = client.get("/v1/sessions", headers=auth).json()[0]["id"]
    url = f"/v1/sessions/{sid}/input"
    assert client.post(url, json={"text": "also do X", "enter": True}, headers=auth).status_code == 202
    assert client.post(url, json={"text": "and Y", "enter": True}, headers=auth).status_code == 202
    assert pane.sent == []  # Enter would have picked its first choice
    assert client.post(url, json={"key": "Escape"}, headers=auth).status_code == 204  # keys go at once
    pane.sent.clear()
    app.state.monitor.tick()
    assert pane.sent == []  # still showing: still held
    pane.screen = screens.IDLE
    app.state.monitor.tick()  # gone: in they go, in order
    assert pane.sent == [("text", "also do X"), ("key", "Enter"), ("text", "and Y"), ("key", "Enter")]
    assert app.state.directory.held(sid) == 0
    assert client.post(url, json={"text": "now", "enter": True}, headers=auth).status_code == 204


@pytest.mark.parametrize("login_screen", [screens.LOGIN_CODE, screens.ONBOARD_CODE], ids=["login", "onboarding"])
def test_login_code_goes_into_the_dialog_and_never_the_chat(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, login_screen: str
) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.IDLE
    app.state.monitor.tick()
    row = client.get("/v1/sessions", headers=auth).json()[0]
    url = f"/v1/sessions/{row['id']}/input"
    pane.screen = login_screen  # it came up since the last monitor tick
    code = {"text": "example-code", "enter": True}
    assert client.post(url, headers=auth, json=code).status_code == 204
    assert pane.sent == [("text", "example-code"), ("key", "Enter")]
    assert app.state.directory.held(row["id"]) == 0

    app.state.monitor.tick()
    pending = client.get("/v1/sessions", headers=auth).json()[0]["pending"]
    assert pending["takes_text"] and pending["login"] and not pending["options"]
    pane.screen = screens.IDLE
    assert client.post(url, headers=auth, json={**code, "dialog_rule": "login-code"}).status_code == 409
    assert len(pane.sent) == 2


def test_messages_held_through_a_login_are_dropped_with_notice(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.PERMISSION
    app.state.monitor.tick()
    sid = client.get("/v1/sessions", headers=auth).json()[0]["id"]
    url = f"/v1/sessions/{sid}"
    assert client.post(f"{url}/input", headers=auth, json={"text": "before login", "enter": True}).status_code == 202
    pane.screen = screens.LOGIN_SELECT
    app.state.monitor.tick()
    assert client.post(f"{url}/input", headers=auth, json={"text": "example-code", "enter": True}).status_code == 202
    pane.screen = screens.LOGIN_CODE
    app.state.monitor.tick()
    held = client.get(url, headers=auth).json()["held_inputs"]
    assert len(held) == 2
    assert client.post(f"{url}/held-inputs/{held[1]['id']}/type-now", headers=auth).status_code == 409

    pane.screen = screens.PERMISSION  # the login ended, even though another dialog replaced it
    assert app.state.monitor.tick().sessions_changed
    shown = client.get(url, headers=auth).json()
    assert shown["held_inputs"] == [] and shown["login_input_notice_id"]
    notice_id = shown["login_input_notice_id"]
    assert notice_id
    pane.screen = screens.IDLE
    app.state.monitor.tick()
    assert pane.sent == []
    assert (
        client.post(f"{url}/input", headers=auth, json={"text": "hello", "dialog_rule": "login-code"}).status_code
        == 409
    )
    assert client.get(url, headers=auth).json()["login_input_notice_id"] == notice_id
    assert client.post(f"{url}/input", headers=auth, json={"text": "hello", "enter": True}).status_code == 204
    assert client.get(url, headers=auth).json()["login_input_notice_id"] is None
    assert pane.sent == [("text", "hello"), ("key", "Enter")]


def test_held_input_can_be_typed_into_the_dialog_or_cancelled(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.PERMISSION
    app.state.monitor.tick()
    sid = client.get("/v1/sessions", headers=auth).json()[0]["id"]
    url = f"/v1/sessions/{sid}"
    for message in ("cancel this", "type this"):
        assert client.post(f"{url}/input", headers=auth, json={"text": message, "enter": True}).status_code == 202
    waiting = client.get(url, headers=auth).json()["held_inputs"]
    assert [item["delivery"] for item in waiting] == ["auto", "auto"]
    cancel, send = (item["id"] for item in waiting)
    assert client.delete(f"{url}/held-inputs/{cancel}", headers=auth).status_code == 204
    assert client.post(f"{url}/held-inputs/{send}/type-now", headers=auth).status_code == 204
    assert client.post(f"{url}/held-inputs/{send}/type-now", headers=auth).status_code == 404
    pane.screen = screens.IDLE
    app.state.monitor.tick()
    assert pane.sent == [("text", "type this"), ("key", "Enter")]


def test_text_held_for_an_unknown_dialog_waits_for_the_owner(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    config = tmp_path / "config"
    runtimes = config / "runtimes"
    runtimes.mkdir(parents=True)
    (runtimes / "claude-code.toml").write_text(
        """
replace = true
name = "claude-code"
binary = "claude"
default_state = "idle"
[[rules]]
name = "dialog-footer"
state = "needs_answer"
pattern = "Esc to cancel"
[[rules]]
name = "known-tip"
state = "needs_answer"
pattern = "A known tip"
deliver_after = true
"""
    )
    app = make_app(config_dir=config)
    client = TestClient(app)
    _, token = app.state.tokens.create("phone")
    headers = {"Authorization": f"Bearer {token}"}
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.LOGIN_CODE
    app.state.monitor.tick()
    [session] = client.get("/v1/sessions", headers=headers).json()
    assert session["matched_rule"] == "dialog-footer"
    url = f"/v1/sessions/{session['id']}"
    assert client.post(f"{url}/input", headers=headers, json={"text": "example-code", "enter": True}).status_code == 202
    pane.screen = screens.IDLE
    app.state.monitor.tick()
    shown = client.get(url, headers=headers).json()
    [held] = shown["held_inputs"]
    assert held["delivery"] == "owner"
    assert pane.sent == []
    assert client.post(f"{url}/input", headers=headers, json={"text": "next message", "enter": True}).status_code == 204
    assert pane.sent == [("text", "next message"), ("key", "Enter")]
    pane.sent.clear()

    pane.screen = "A known tip"
    app.state.monitor.tick()
    assert client.post(f"{url}/input", headers=headers, json={"text": "hello", "enter": True}).status_code == 202
    pane.screen = screens.IDLE
    app.state.monitor.tick()
    assert pane.sent == [("text", "hello"), ("key", "Enter")]
    assert client.get(url, headers=headers).json()["held_inputs"] == [held]
    assert client.delete(f"{url}/held-inputs/{held['id']}", headers=headers).status_code == 204


def test_ending_a_session_clears_its_live_login_notice(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    created = client.post("/v1/sessions", json={"runtime": "claude-code", "cwd": str(tmp_path)}, headers=auth).json()
    sid = created["id"]
    [pane] = tmux.panes.values()
    pane.screen = screens.LOGIN_SELECT
    app.state.monitor.tick()
    url = f"/v1/sessions/{sid}"
    assert client.post(f"{url}/input", headers=auth, json={"text": "example-code"}).status_code == 202
    pane.screen = screens.IDLE
    app.state.monitor.tick()
    assert client.get(url, headers=auth).json()["login_input_notice_id"]
    assert not app.state.directory.held(sid)
    assert client.delete(url, headers=auth).status_code == 204
    assert sid not in app.state.directory._login_dropped


def test_a_held_message_whose_automatic_send_fails_goes_back_to_the_owner(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.PERMISSION
    app.state.monitor.tick()
    sid = client.get("/v1/sessions", headers=auth).json()[0]["id"]
    url = f"/v1/sessions/{sid}"
    assert client.post(f"{url}/input", headers=auth, json={"text": "after it", "enter": True}).status_code == 202

    def broken(*_: object, **__: object) -> None:
        from muxtower.errors import Conflict

        raise Conflict("the pane did not take it")

    monkeypatch.setattr(app.state.directory, "send_input", broken)
    pane.screen = screens.IDLE
    app.state.monitor.tick()
    [held] = client.get(url, headers=auth).json()["held_inputs"]
    assert held["delivery"] == "owner"  # kept, for the owner to send or drop: never retried blindly, nor lost
    app.state.monitor.tick()
    assert client.get(url, headers=auth).json()["held_inputs"] == [held]  # not tried again by itself
