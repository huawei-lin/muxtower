"""Runs against a real tmux server on a throwaway socket. Skipped where tmux is not installed."""

import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from muxtower.app import create_app
from muxtower.config import load_settings

# ruff: noqa: S603, S607 - tests call the tmux on PATH with fixed argv
pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not installed")


def _drop(socket: str) -> None:
    """The throwaway server ended and its socket file removed (kill-server can leave it behind): test runs
    must not pile them up in the owner's tmux folder."""
    subprocess.run(["tmux", "-L", socket, "kill-server"], capture_output=True)
    tmpdir = Path(os.environ.get("TMUX_TMPDIR", "/tmp")) / f"tmux-{os.getuid()}"  # noqa: S108
    (tmpdir / socket).unlink(missing_ok=True)


def test_launch_type_capture_terminate(tmp_path: Path) -> None:
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    runtimes = tmp_path / "config" / "runtimes"
    runtimes.mkdir(parents=True)
    (runtimes / "shell.toml").write_text('name = "shell"\nbinary = "sh"\n')
    settings = load_settings(
        config_file=tmp_path / "none.toml",
        env={},
        overrides={
            "state_dir": tmp_path / "state",
            "config_dir": tmp_path / "config",
            "tmux_socket": socket,
            "adopt_sockets": [],
            "serve_ui": False,
        },
    )
    app = create_app(settings, run_loops=False)
    client = TestClient(app)
    _, token = app.state.tokens.create("test")
    auth = {"Authorization": f"Bearer {token}"}
    try:
        session = client.post("/v1/sessions", json={"runtime": "shell", "cwd": str(tmp_path)}, headers=auth).json()
        sid = session["id"]
        client.post(f"/v1/sessions/{sid}/input", json={"text": "echo mux-$((40+2))", "enter": True}, headers=auth)
        deadline = time.monotonic() + 5
        while "mux-42" not in client.get(f"/v1/sessions/{sid}/screen", headers=auth).json()["text"]:
            assert time.monotonic() < deadline, "typed command never showed up"
            time.sleep(0.1)
        app.state.monitor.tick()
        assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["state"] == "unknown"

        def width() -> str:
            argv = ["tmux", "-L", socket, "display", "-p", "-t", session["tmux_pane"], "#{window_width}"]
            out = subprocess.run(argv, capture_output=True, text=True)  # noqa: S603
            return out.stdout.strip()

        client.post(f"/v1/sessions/{sid}/resize", json={"cols": 50, "rows": 10}, headers=auth)
        assert width() == "50"
        client.post(f"/v1/sessions/{sid}/resize/release", headers=auth)
        assert width() == "50"  # no terminal attached to fit: the last size stays (see below)
        assert client.delete(f"/v1/sessions/{sid}", headers=auth).status_code == 204  # archived: ended, kept
        app.state.monitor.tick()
        assert [s["id"] for s in client.get("/v1/sessions", headers=auth).json() if not s["archived_at"]] == []
    finally:
        _drop(socket)


def test_resize_fits_the_pane_even_in_a_split_window() -> None:
    from muxtower.infra.tmux import TmuxCli
    from muxtower.terminal.ports import PaneRef

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    try:
        pane = tmux.new_session(socket, "split", "/", ["sh"], {}, 120, 40)
        subprocess.run(["tmux", "-L", socket, "split-window", "-h", "-t", pane.pane_id, "sh"], check=True)
        tmux.resize(PaneRef(socket, pane.pane_id), 48, 30)
        size = subprocess.run(
            ["tmux", "-L", socket, "display-message", "-p", "-t", pane.pane_id, "#{pane_width}x#{pane_height}"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()  # fmt: skip
        assert size == "48x30"
    finally:
        _drop(socket)


def test_release_gives_the_window_its_automatic_size_back() -> None:
    from muxtower.infra.tmux import TmuxCli
    from muxtower.terminal.ports import PaneRef

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    try:
        pane = PaneRef(socket, tmux.new_session(socket, "fit", "/", ["sh"], {}, 120, 40).pane_id)
        tmux.resize(pane, 48, 30)
        tmux.release_size(pane)
        option = subprocess.run(
            ["tmux", "-L", socket, "show-options", "-w", "-t", pane.pane_id, "window-size"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()  # fmt: skip
        assert option == ""  # not pinned to manual: an attaching terminal sizes it again
    finally:
        _drop(socket)


def test_a_narrowed_pane_shows_no_line_wider_than_itself() -> None:
    from muxtower.infra.tmux import TmuxCli
    from muxtower.terminal.ports import PaneRef

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    try:
        script = "printf '%080d\\n' 0 | tr 0 x; sleep 30"  # a line as wide as the pane, like a rule of ─
        pane = PaneRef(socket, tmux.new_session(socket, "fit", "/", ["sh", "-c", script], {}, 80, 10).pane_id)
        time.sleep(0.5)
        tmux.resize(pane, 50, 10)  # a phone fits it: tmux rewraps the line in two
        time.sleep(0.3)
        shown = tmux.capture(pane, ansi=True, history=20) or ""
        assert max(len(line) for line in shown.split("\n")) <= 50
        assert "x" * 80 in (tmux.capture(pane, history=20) or "")  # screen rules still see it whole
    finally:
        _drop(socket)


def test_the_box_capture_says_where_the_cursor_is() -> None:
    """A made-up input line: a faint ghost with the cursor put back on its first cell, as an agent draws one."""
    from muxtower.infra.tmux import TmuxCli
    from muxtower.terminal.ports import PaneRef

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    try:
        script = "printf 'done\\n\\n> \\033[2mtry this\\033[0m\\033[8D'; sleep 30"
        pane = PaneRef(socket, tmux.new_session(socket, "ghost", "/", ["sh", "-c", script], {}, 40, 6).pane_id)
        time.sleep(0.5)
        captured = tmux.capture_box(pane)
        assert captured is not None
        shown, cursor = captured
        # tmux leaves a line's closing reset off (it goes to the start of the next drawn cell)
        assert shown.split("\n")[2].startswith("> \x1b[2mtry this") and cursor == (2, 2)
        assert tmux.capture_box(PaneRef(socket, "%999")) is None
    finally:
        _drop(socket)


def test_an_agent_is_not_launched_as_another_claude_session_s_child(tmp_path: Path) -> None:
    """A daemon started from inside a Claude Code session, on a tmux server started from one too."""
    from muxtower.infra.tmux import TmuxCli

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    marked = {**os.environ, "CLAUDE_CODE_CHILD_SESSION": "1", "CLAUDE_CODE_BRIDGE_SESSION_ID": "x"}
    subprocess.run(["tmux", "-L", socket, "new-session", "-d", "-s", "first"], env=marked, check=True)
    try:
        out = tmp_path / "env.txt"
        TmuxCli().new_session(
            socket, "agent", str(tmp_path), ["sh", "-c", f"env > {out}"], {"KEPT": "1"}, 80, 24
        )  # fmt: skip
        deadline = time.monotonic() + 5
        while not out.exists() or "KEPT" not in out.read_text():
            assert time.monotonic() < deadline, "the agent never ran"
            time.sleep(0.1)
        seen = out.read_text()
        assert "CLAUDE_CODE_CHILD_SESSION" not in seen and "CLAUDE_CODE_BRIDGE_SESSION_ID" not in seen
        assert "KEPT=1" in seen
    finally:
        _drop(socket)


def test_a_pasted_message_arrives_whole(tmp_path: Path) -> None:
    from muxtower.infra.tmux import TmuxCli
    from muxtower.terminal.ports import PaneRef

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    out = tmp_path / "out.txt"
    tmux = TmuxCli()
    pane = tmux.new_session(socket, "cat", str(tmp_path), ["sh", "-c", f"stty raw -echo; cat > {out}"], {}, 80, 24)
    try:
        time.sleep(0.3)
        text = "\n".join(f"[11:{i:02d}] Them: line {i}, with some words to make it long enough" for i in range(57))
        tmux.paste(PaneRef(socket=socket, pane_id=pane.pane_id), text)
        deadline = time.monotonic() + 5
        while not out.exists() or len(out.read_bytes()) < len(text):
            assert time.monotonic() < deadline, "the paste never arrived"
            time.sleep(0.1)
        assert out.read_text().replace("\r", "\n") == text  # all ~4 KB, nothing dropped
    finally:
        _drop(socket)


def test_giving_the_size_back_with_no_terminal_attached_keeps_it(tmp_path: Path) -> None:
    """Not tmux's default 80x24: the agent would redraw narrow for whoever opens it next."""
    from muxtower.infra.tmux import TmuxCli

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    pane = tmux.new_session(socket, "agent", str(tmp_path), ["sleep", "30"], {}, 80, 24)
    try:
        tmux.resize(pane, 220, 50)
        tmux.release_size(pane)
        size = subprocess.run(
            ["tmux", "-L", socket, "display-message", "-p", "-t", pane.pane_id, "#{pane_width}x#{pane_height}"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()  # fmt: skip
        window_size = subprocess.run(
            ["tmux", "-L", socket, "show-options", "-w", "-t", pane.pane_id, "window-size"],
            capture_output=True, text=True, check=False,
        ).stdout.strip()  # fmt: skip
        assert size == "220x50" and window_size == ""  # kept, and no longer pinned
    finally:
        _drop(socket)


def test_an_agent_is_looked_up_on_the_path_the_tmux_server_runs_it_with(tmp_path: Path) -> None:
    from muxtower.infra.tmux import TmuxCli

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    assert tmux.finds(socket, "sh") and not tmux.finds(socket, "no-such-agent")  # no server yet: ours
    (tmp_path / "agent").write_text("#!/bin/sh\n")
    (tmp_path / "agent").chmod(0o755)
    tmux.new_session(socket, "agent", str(tmp_path), ["sleep", "30"], {}, 80, 24)
    try:
        subprocess.run(["tmux", "-L", socket, "set-environment", "-g", "PATH", f"{tmp_path}:/usr/bin:/bin"], check=True)
        assert tmux.finds(socket, "agent") and tmux.finds(socket, "sh")
    finally:
        _drop(socket)


def test_what_a_new_session_inherits_is_read_from_the_server_once_it_runs(tmp_path: Path) -> None:
    from muxtower.infra.tmux import TmuxCli

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    assert tmux.inherited(socket, "PATH") == os.environ["PATH"]  # no server yet: ours
    assert tmux.inherited(socket, "MUXTOWER_TEST_NO_SUCH_VARIABLE") is None
    tmux.new_session(socket, "agent", str(tmp_path), ["sleep", "30"], {}, 80, 24)
    try:
        set_env = ["tmux", "-L", socket, "set-environment", "-g"]
        subprocess.run([*set_env, "MUXTOWER_TEST_CONFIG", '{"mcp": {}}'], check=True)
        assert tmux.inherited(socket, "MUXTOWER_TEST_CONFIG") == '{"mcp": {}}'
        subprocess.run([*set_env, "-r", "MUXTOWER_TEST_CONFIG"], check=True)
        assert tmux.inherited(socket, "MUXTOWER_TEST_CONFIG") is None
        assert tmux.inherited(socket, "MUXTOWER_TEST_NO_SUCH_VARIABLE") is None
    finally:
        _drop(socket)


def test_a_long_first_prompt_arrives_whole_and_an_agent_that_exits_at_once_is_an_error(tmp_path: Path) -> None:
    import json

    from muxtower.infra.tmux import TmuxCli

    prompt = ("📱✅🤝🔒 “quoted” 'single' \"double\" https://example.com/?a=b&c • 中文\n" * 40) + "ends;"
    out = tmp_path / "argv.json"
    write = f"import json,sys,time; open({str(out)!r},'w').write(json.dumps(sys.argv[1:])); time.sleep(5)"
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    try:
        env = {"MUXTOWER_SESSION_ID": "0a1b2c3d4e5f"}
        pane = tmux.new_session(socket, "prompt", str(tmp_path), ["python3", "-c", write, "--", prompt], env, 120, 40)
        assert tmux.started(pane) is None
        assert json.loads(out.read_text()) == ["--", prompt]
        failing = ["sh", "-c", "sleep 0.2; echo 'Error: Invalid MCP configuration'; exit 1"]
        pane = tmux.new_session(socket, "fails", str(tmp_path), failing, env, 120, 40)
        assert tmux.started(pane) == "Error: Invalid MCP configuration"
        assert all(p.session_name != "fails" for p in tmux.list_panes(socket))  # closed
    finally:
        _drop(socket)


def test_launch_marks_read_what_muxtower_left_on_a_pane(tmp_path: Path) -> None:
    from muxtower.infra.tmux import TmuxCli
    from muxtower.terminal.ports import PaneRef

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    env = {"MUXTOWER_SESSION_ID": "0a1b2c3d4e5f", "MUXTOWER_HOOK_TOKEN": "made-up-token"}
    try:
        pane = tmux.new_session(socket, "mxt-0a1b2c3d", str(tmp_path), ["sh", "-c", "sleep 30"], env, 80, 24)
        marks = tmux.launch_marks(pane)
        assert marks is not None and marks.session_name == "mxt-0a1b2c3d"
        assert marks.env == env and "sleep 30" in marks.start_command and marks.created > 0
        assert tmux.launch_marks(PaneRef(socket, "%999")) is None  # not there: never another pane's marks
        tmux.kill_pane(pane)
        assert tmux.launch_marks(pane) is None
    finally:
        _drop(socket)


def test_a_launch_files_secrets_reach_the_agent_and_no_command_line(tmp_path: Path) -> None:
    """The pane's command is the wrapper's: the token is in neither its command, tmux's environment nor any
    file once the agent runs, and the agent's own environment holds it, which `agent_env` reads back."""
    from muxtower.infra.tmux import TmuxCli
    from muxtower.sessions.launch_files import LaunchFiles

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    files = LaunchFiles(tmp_path / "launch")
    launch = files.write("0a1b2c3d4e5f", {"MUXTOWER_HOOK_TOKEN": "tok-a1b2c3"})
    seen = tmp_path / "seen"
    agent = ["sh", "-c", f'printf %s "$MUXTOWER_HOOK_TOKEN" > {seen}; sleep 30']
    try:
        pane = tmux.new_session(socket, "mxt-0a1b2c3d", str(tmp_path), agent, {"MUXTOWER_SESSION_ID": "0a1b2c3d4e5f"},
                                80, 24, launch)  # fmt: skip
        deadline = time.monotonic() + 10
        while not (seen.exists() and seen.read_text()):
            assert time.monotonic() < deadline, "the agent never started"
            time.sleep(0.1)
        assert seen.read_text() == "tok-a1b2c3" and not launch.exists()
        marks = tmux.launch_marks(pane)
        assert marks is not None and "tok-a1b2c3" not in marks.start_command
        assert marks.env == {"MUXTOWER_SESSION_ID": "0a1b2c3d4e5f"}  # nothing secret on tmux
        assert tmux.agent_env(pane, ("MUXTOWER_HOOK_TOKEN",)) == {"MUXTOWER_HOOK_TOKEN": "tok-a1b2c3"}
        tmux.kill_pane(pane)
    finally:
        _drop(socket)


@pytest.mark.skipif(not Path("/proc").is_dir(), reason="the reaper is checked where /proc tells it")
def test_a_child_that_ignores_the_hangup_and_sigterm_is_ended_by_escalation(tmp_path: Path) -> None:
    import signal
    import sys

    from muxtower.infra.procfs import alive, started_at
    from muxtower.infra.reaper import ProcfsReaper
    from muxtower.infra.tmux import TmuxCli
    from muxtower.runtimes.spec import StopConfig
    from muxtower.sessions.stopping import StopEscalation

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    ready = tmp_path / "ready"
    stubborn = (
        "import signal, time; signal.signal(signal.SIGHUP, signal.SIG_IGN); "
        f"signal.signal(signal.SIGTERM, signal.SIG_IGN); open({str(ready)!r}, 'w').close(); time.sleep(60)"
    )
    pid, started = 0, None
    try:
        pane = tmux.new_session(socket, "mxt-0a1b2c3d", str(tmp_path), [sys.executable, "-c", stubborn], {}, 80, 24)
        deadline = time.monotonic() + 10
        while not ready.exists():
            assert time.monotonic() < deadline, "the child never started"
            time.sleep(0.05)
        pid = next(p.pid for p in tmux.list_panes(socket) if p.pane_id == pane.pane_id)
        started = started_at(pid)
        stopping = StopEscalation(ProcfsReaper(), run=lambda work: work())  # waits out both graces here
        grace = StopConfig(grace_seconds=1, escalate=True)
        closing = stopping.before_close("0a1b2c3d4e5f", "shell", grace, pid, Path(sys.executable).name)
        assert closing is not None and closing.family[0].pid == pid
        tmux.kill_session(socket, "mxt-0a1b2c3d")
        time.sleep(0.2)
        assert alive(pid), "it ignored the hangup"
        stopping.after_close(closing)
        deadline = time.monotonic() + 3
        while alive(pid) and started_at(pid) == started:
            assert time.monotonic() < deadline, "still running after SIGKILL"
            time.sleep(0.05)
    finally:
        if pid and started is not None and alive(pid) and started_at(pid) == started:
            os.kill(pid, signal.SIGKILL)  # the very process this test started: never another
        _drop(socket)


def test_sigkilled_session_is_kept_interrupted_and_clean_exit_is_dropped(tmp_path: Path) -> None:
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    runtimes = tmp_path / "config" / "runtimes"
    runtimes.mkdir(parents=True)
    (runtimes / "agent.toml").write_text('name = "agent"\nbinary = "sh"\n')
    settings = load_settings(
        config_file=tmp_path / "none.toml",
        env={},
        overrides={
            "state_dir": tmp_path / "state",
            "config_dir": tmp_path / "config",
            "tmux_socket": socket,
            "adopt_sockets": [],
            "serve_ui": False,
        },
    )
    app = create_app(settings, run_loops=False)
    app.state.monitor.processes = None  # only the test shells, no agent discovery
    client = TestClient(app)
    _, token = app.state.tokens.create("test")
    auth = {"Authorization": f"Bearer {token}"}
    try:
        killed = client.post("/v1/sessions", json={"runtime": "agent", "cwd": str(tmp_path)}, headers=auth).json()
        clean = client.post("/v1/sessions", json={"runtime": "agent", "cwd": str(tmp_path)}, headers=auth).json()
        app.state.monitor.tick()

        # Verify remain-on-exit failed was applied on the launched pane.
        opt = subprocess.run(
            ["tmux", "-L", socket, "show-options", "-p", "-v", "-t", killed["tmux_pane"], "remain-on-exit"],
            capture_output=True, text=True, check=True,
        ).stdout.strip()  # fmt: skip
        assert opt == "failed"

        # Simulate OOM SIGKILL on the first session and normal exit 0 on the second.
        client.post(f"/v1/sessions/{killed['id']}/input", json={"text": "kill -9 $$", "enter": True}, headers=auth)
        client.post(f"/v1/sessions/{clean['id']}/input", json={"text": "exit 0", "enter": True}, headers=auth)

        deadline = time.monotonic() + 5
        while True:
            app.state.monitor.tick()
            kept_rec = app.state.sessions.repo.get(killed["id"])
            clean_rec = app.state.sessions.repo.get(clean["id"])
            if kept_rec is not None and kept_rec.interrupted_at is not None and clean_rec is None:
                break
            assert time.monotonic() < deadline, "expected killed session interrupted and clean session gone"
            time.sleep(0.1)

        assert app.state.sessions.tmux.list_panes(socket) == []  # dead pane cleaned up
        assert [s.id for s in app.state.recovery.interrupted()] == [killed["id"]]
    finally:
        _drop(socket)


def test_dead_pane_cleanup_checks_inside_tmux_after_a_respawn(tmp_path: Path) -> None:
    from dataclasses import replace

    from muxtower.infra.tmux import TmuxCli

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    try:
        env = {"MUXTOWER_SESSION_ID": "0a1b2c3d4e5f"}
        ref = tmux.new_session(socket, "mxt-0a1b2c3d", str(tmp_path), ["sh"], env, 80, 24)
        live = tmux.pane_info(ref)
        assert live and not live.dead
        tmux.keep_failed(live)
        tmux.send_text(ref, "exit 1")
        tmux.send_key(ref, "Enter")
        deadline = time.monotonic() + 5
        while not ((dead := tmux.pane_info(ref)) and dead.dead):
            assert time.monotonic() < deadline, "exit not retained"
            time.sleep(0.05)
        assert dead.dead_status == 1
        for stale in (replace(dead, server_id="1:2"), replace(dead, session_id="other"), replace(dead, pid=1)):
            tmux.discard_dead(stale)
            assert tmux.pane_info(ref) == dead
        subprocess.run(["tmux", "-L", socket, "respawn-pane", "-t", ref.pane_id, "sleep", "30"], check=True)
        tmux.discard_dead(dead)
        replacement = tmux.pane_info(ref)
        assert replacement and not replacement.dead
    finally:
        _drop(socket)


def test_startup_cannot_close_unmarked_or_replaced_panes(tmp_path: Path) -> None:
    from muxtower.infra.tmux import TmuxCli

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    try:
        for name, mark in (("unmarked", ""), ("replaced", "0a1b2c3d4e5f")):
            ref = tmux.new_session(socket, name, str(tmp_path), ["sh"], {"MUXTOWER_SESSION_ID": mark}, 80, 24)
            if mark:
                subprocess.run(["tmux", "-L", socket, "respawn-pane", "-k", "-t", ref.pane_id, "sh"], check=True)
            tmux.send_text(ref, "exit 1")
            tmux.send_key(ref, "Enter")
            deadline = time.monotonic() + 5
            while not ((dead := tmux.pane_info(ref)) and dead.dead):
                assert time.monotonic() < deadline
                time.sleep(0.05)
            assert tmux.started(ref) is not None
            assert tmux.pane_info(ref) == dead
    finally:
        _drop(socket)


def test_antigravity_approval_detected_with_user_history_in_real_tmux(tmp_path: Path) -> None:
    """Real-tmux verification: an Antigravity approval dialog below a `> ` user message (including
    sandbox bypass and wrapped choices) transitions the session to needs_permission and approves via keys."""
    import sys

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    script = tmp_path / "fake_agy.py"
    script.write_text(
        "import sys, termios, tty\n"
        "screen = (\n"
        "    '> 请帮我 fetch origin\\n\\n'\n"
        "    'Command\\n' + '─' * 40 + '\\n\\n'\n"
        "    'Requesting permission for:\\n   git fetch origin\\n\\n'\n"
        "    '🔓 Allow sandbox bypass for command execution?\\n'\n"
        "    '> 1. Yes, run command\\n'\n"
        "    '  2. Yes, and always allow in this conversation for commands that start with\\n'\n"
        "    \"     'git fetch'\\n\"\n"
        "    '  3. No, cancel\\n\\n'\n"
        "    '  ↑/↓ Navigate · tab Amend · ctrl+g edit/expand command\\n'\n"
        "    'esc to cancel                                   Gemini · high'\n"
        ")\n"
        "sys.stdout.write('\\x1b[2J\\x1b[H' + screen)\n"
        "sys.stdout.flush()\n"
        "fd = sys.stdin.fileno()\n"
        "old = termios.tcgetattr(fd)\n"
        "try:\n"
        "    tty.setraw(fd)\n"
        "    buf = b''\n"
        "    while True:\n"
        "        ch = sys.stdin.buffer.read(1)\n"
        "        if not ch:\n"
        "            break\n"
        "        buf += ch\n"
        "        if b'\\r' in buf:\n"
        "            break\n"
        "finally:\n"
        "    termios.tcsetattr(fd, termios.TCSADRAIN, old)\n"
        "sys.stdout.write('\\x1b[2J\\x1b[HAPPROVED:' + repr(buf) + '\\n>\\n' + '─' * 20 + '\\n? for shortcuts\\n')\n"
        "sys.stdout.flush()\n"
        "import time; time.sleep(30)\n",
        encoding="utf-8",
    )
    runtimes = tmp_path / "config" / "runtimes"
    runtimes.mkdir(parents=True)
    (runtimes / "antigravity.toml").write_text(
        f'name = "antigravity"\nbinary = "{sys.executable}"\n',
        encoding="utf-8",
    )
    settings = load_settings(
        config_file=tmp_path / "none.toml",
        env={},
        overrides={
            "state_dir": tmp_path / "state",
            "config_dir": tmp_path / "config",
            "tmux_socket": socket,
            "adopt_sockets": [],
            "serve_ui": False,
        },
    )
    app = create_app(settings, run_loops=False)
    client = TestClient(app)
    _, token = app.state.tokens.create("test")
    auth = {"Authorization": f"Bearer {token}"}
    try:
        created = client.post(
            "/v1/sessions",
            json={"runtime": "antigravity", "cwd": str(tmp_path), "args": [str(script)]},
            headers=auth,
        )
        assert created.status_code == 201, created.text
        sid = created.json()["id"]

        deadline = time.monotonic() + 5
        view = None
        while time.monotonic() < deadline:
            app.state.monitor.tick()
            view = client.get(f"/v1/sessions/{sid}", headers=auth).json()
            if view["state"] == "needs_permission":
                break
            time.sleep(0.1)
        assert view is not None and view["state"] == "needs_permission", view
        assert view["needs_attention"] is True
        assert view["pending"]["detail"] == "Allow sandbox bypass for command execution?"
        assert [o["key"] for o in view["pending"]["options"]] == ["1", "2", "3"]

        approved = client.post(f"/v1/sessions/{sid}/approve", json={"option": "2"}, headers=auth)
        assert approved.status_code == 200, approved.text

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            app.state.monitor.tick()
            view = client.get(f"/v1/sessions/{sid}", headers=auth).json()
            if view["state"] == "idle":
                break
            time.sleep(0.1)
        assert view["state"] == "idle", view
        pane_text = app.state.sessions.tmux.capture(app.state.sessions.repo.get(sid).pane) or ""
        assert "APPROVED:" in pane_text and "\\x1b[B" in pane_text
    finally:
        _drop(socket)
