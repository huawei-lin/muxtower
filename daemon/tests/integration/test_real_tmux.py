"""Runs against a real tmux server on a throwaway socket. Skipped where tmux is not installed."""

import os
import shutil
import subprocess
import sys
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


def test_non_ascii_and_control_input_uses_real_bracketed_paste_framing(tmp_path: Path) -> None:
    """Against a real tmux pane with bracketed paste (mode 2004) enabled, non-ASCII (CJK, curly quotes,
    Option-key symbols) and control/escape payloads arrive inside a single \\x1b[200~...\\x1b[201~ frame
    without breakout, while short printable ASCII stays typed verbatim."""
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    out = tmp_path / "pty.bin"
    ready = tmp_path / "ready"
    reader = tmp_path / "pty_reader.py"
    reader.write_text(
        "#!/usr/bin/env python3\n"
        "import pathlib, select, sys, termios, time, tty\n"
        "fd = sys.stdin.fileno()\n"
        "old = termios.tcgetattr(fd)\n"
        "tty.setraw(fd)\n"
        "sys.stdout.write('\\x1b[?2004h')\n"
        "sys.stdout.flush()\n"
        f"pathlib.Path({str(ready)!r}).write_text('ok')\n"
        f"out = open({str(out)!r}, 'wb')\n"
        "end = time.monotonic() + 15\n"
        "try:\n"
        "    while time.monotonic() < end:\n"
        "        r, _, _ = select.select([fd], [], [], 0.05)\n"
        "        if r:\n"
        "            chunk = sys.stdin.buffer.read1(4096)\n"
        "            if not chunk:\n"
        "                break\n"
        "            out.write(chunk)\n"
        "            out.flush()\n"
        "finally:\n"
        "    out.close()\n"
        "    termios.tcsetattr(fd, termios.TCSADRAIN, old)\n"
    )
    reader.chmod(0o755)
    runtimes = tmp_path / "config" / "runtimes"
    runtimes.mkdir(parents=True)
    (runtimes / "pty.toml").write_text(f'name = "pty"\nbinary = "{reader}"\n')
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
        sid = client.post("/v1/sessions", json={"runtime": "pty", "cwd": str(tmp_path)}, headers=auth).json()["id"]
        deadline = time.monotonic() + 5
        while not ready.exists():
            assert time.monotonic() < deadline, "pty reader never enabled bracketed paste"
            time.sleep(0.05)
        time.sleep(0.1)

        def send_and_read(text: str) -> bytes:
            before = out.stat().st_size if out.exists() else 0
            res = client.post(f"/v1/sessions/{sid}/input", json={"text": text, "enter": False}, headers=auth)
            assert res.status_code == 204
            wait_until = time.monotonic() + 3
            while (not out.exists() or out.stat().st_size == before) and time.monotonic() < wait_until:
                time.sleep(0.02)
            time.sleep(0.1)
            return out.read_bytes()[before:]

        curly = "测试“双引号”‘单引号’µ∆√…·"
        assert send_and_read(curly) == b"\x1b[200~" + curly.encode("utf-8") + b"\x1b[201~"

        tabbed = "col1\tcol2"
        assert send_and_read(tabbed) == b"\x1b[200~col1\tcol2\x1b[201~"

        breakout = "before \x1b[201~\x1b[“n \x1b[20\x1b[201~1~ after"
        got = send_and_read(breakout)
        assert got.startswith(b"\x1b[200~") and got.endswith(b"\x1b[201~")
        assert b"\x1b[201~" not in got[len(b"\x1b[200~") : -len(b"\x1b[201~")]
        assert "before [“n [201~ after".encode() == got[len(b"\x1b[200~") : -len(b"\x1b[201~")]

        assert send_and_read('say "hello";') == b'say "hello";'
        assert send_and_read("/model") == b"/model"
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


@pytest.mark.parametrize("width", [46, 150])
def test_goal_and_timer_in_terminal_status_only(width: int) -> None:
    from muxtower.runtimes.spec import load_runtimes

    socket = f"mxt-goal-{uuid.uuid4().hex[:8]}"
    runtime = load_runtimes(None)["antigravity"]
    rule = "─" * (width - 2)
    screen = (
        "  ● Goal: Past\n  ● 1m timer running\n"
        f"{rule}\n> /goal paused\n{rule}\n"
        "  ● \x1b[1mGoal: Build “版本” µ∆√\x1b[0m\n  ● [10:05:45] 16m timer running\n"
        f"{rule}\n? for shortcuts"
    )
    cmd = ["tmux", "-L", socket]
    try:
        subprocess.run(
            [
                *cmd,
                "-f",
                "/dev/null",
                "new-session",
                "-d",
                "-x",
                str(width),
                "-y",
                "20",
                "--",
                "sh",
                "-c",
                'printf "%s" "$1"; exec sleep 15',
                "sh",
                screen,
            ],
            check=True,
        )
        deadline = time.monotonic() + 5
        while True:
            capture = subprocess.check_output([*cmd, "capture-pane", "-p"], text=True)
            if "? for shortcuts" in capture:
                break
            assert time.monotonic() < deadline, capture
            time.sleep(0.05)
        assert runtime.footer_status(capture) == ("Build “版本” µ∆√", None)
        assert runtime.background_tasks_of(capture) == ["[10:05:45] 16m timer running"]
    finally:
        _drop(socket)


def test_installed_runtime_permission_modes_start_without_cli_errors(tmp_path: Path) -> None:
    """Every permission mode shipped for an installed runtime must be accepted by that CLI (catches flag drift
    like removed `--full-auto` or `--ask-for-approval untrusted`). Runs with an isolated HOME and never sends
    input, so no host config is touched and no LLM turns are triggered."""
    from muxtower.infra.tmux import TmuxCli
    from muxtower.runtimes.spec import load_runtimes
    from muxtower.sessions.launch import launch_args

    installed = [
        rt.config
        for rt in load_runtimes(None).values()
        if rt.config.permission_modes and shutil.which(rt.config.binary)
    ]
    if not installed:
        pytest.skip("no shipped agent CLIs installed on PATH")

    tmux = TmuxCli()
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    failures: list[str] = []
    try:
        for cfg in installed:
            for idx, mode in enumerate(cfg.permission_modes):
                home = tmp_path / f"{cfg.name}-{idx}-home"
                cwd = tmp_path / f"{cfg.name}-{idx}-cwd"
                home.mkdir()
                cwd.mkdir()
                env = {"HOME": str(home), "MUXTOWER_SESSION_ID": f"0a1b2c3d{idx:04x}"}
                if cfg.account_home_env:
                    account_home = home / (cfg.account_default_folder or "home")
                    account_home.mkdir()
                    env[cfg.account_home_env] = str(account_home)
                argv = [cfg.binary, *launch_args(cfg, mode.id, [], [])]
                pane = tmux.new_session(socket, f"mxt-{cfg.name}-{idx}", str(cwd), argv, env, 100, 35)
                err = tmux.started(pane)
                tmux.kill_pane(pane)
                if err is not None:
                    failures.append(f"{cfg.name} mode {mode.id!r} ({argv}): {err}")
    finally:
        _drop(socket)
    assert not failures, "\n".join(failures)


def test_real_tmux_codex_queued_async_question_detection_and_s_left_delivery(tmp_path: Path) -> None:
    """Real tmux PTY verification: Codex's `Queued follow-up inputs / ? 1 question / shift+← to answer`
    screen is classified as `queued-question` (`needs_answer`, `above_prompt=True`), and `S-Left` delivers
    the real xterm Shift+Left escape sequence (`ESC[1;2D`) to the pane without leaking Escape alone."""
    from muxtower.infra.tmux import TmuxCli
    from muxtower.runtimes.models import AgentState
    from muxtower.runtimes.spec import load_runtimes

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    codex = load_runtimes(None)["codex"]
    capture_file = tmp_path / "keys.bin"
    script = tmp_path / "fake_codex.py"
    script.write_text(
        f"""\
import os, select, sys, termios, tty
sys.stdout.write(
    "• Working (1m 20s • esc to interrupt)\\n\\n"
    "• Queued follow-up inputs\\n"
    "  ? 1 question\\n"
    "    shift+← to answer\\n\\n"
    "────────────────────────────────────────\\n"
    "› Ask Codex to do anything\\n"
    "────────────────────────────────────────\\n"
)
sys.stdout.flush()
fd = sys.stdin.fileno()
old = termios.tcgetattr(fd)
try:
    tty.setraw(fd)
    buf = b""
    deadline = 0
    while deadline < 40:
        r, _, _ = select.select([fd], [], [], 0.1)
        if r:
            buf += os.read(fd, 64)
            if b"\\x1b[1;2D" in buf:
                break
        deadline += 1
    with open({str(capture_file)!r}, "wb") as out:
        out.write(buf)
finally:
    termios.tcsetattr(fd, termios.TCSADRAIN, old)
""",
        encoding="utf-8",
    )
    try:
        ref = tmux.new_session(socket, "codex-async", str(tmp_path), [sys.executable, str(script)], {}, 90, 24)
        deadline = time.monotonic() + 5
        screen = ""
        while time.monotonic() < deadline:
            screen = tmux.capture(ref) or ""
            if "shift+← to answer" in screen:
                break
            time.sleep(0.05)
        classified = codex.classify(screen)
        assert classified.state == AgentState.NEEDS_ANSWER
        assert classified.rule == "queued-question"
        assert classified.above_prompt is True
        assert classified.detail == "1 question"

        for step in codex.open_keys(classified.rule):
            assert step.key is not None
            tmux.send_key(ref, step.key)

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and not capture_file.exists():
            time.sleep(0.05)
        assert capture_file.exists(), "pane did not receive S-Left"
        assert b"\x1b[1;2D" in capture_file.read_bytes()
    finally:
        _drop(socket)


def test_real_tmux_tui_fork_command_and_unicode_prompt(tmp_path: Path) -> None:
    """Real tmux PTY verification for runtimes that fork via `resume` + TUI `fork_command` (e.g. `/fork`)."""
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    fake_cli = tmp_path / "fake-tui.py"
    log_file = tmp_path / "received.log"
    fake_cli.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        f"log = open({str(log_file)!r}, 'a', encoding='utf-8')\n"
        "log.write('ARGV:' + ' '.join(sys.argv[1:]) + '\\n'); log.flush()\n"
        "def prompt():\n"
        "    print('────────────────────\\n>\\n────────────────────\\n? for shortcuts', flush=True)\n"
        "prompt()\n"
        "for line in sys.stdin:\n"
        "    text = line.rstrip('\\r\\n')\n"
        "    log.write('LINE:' + text + '\\n'); log.flush()\n"
        "    if text == '/fork':\n"
        "        print('Forked conversation.\\nTo go back, use: /resume parent-conv', flush=True)\n"
        "    prompt()\n",
        encoding="utf-8",
    )
    fake_cli.chmod(0o755)
    runtimes = tmp_path / "config" / "runtimes"
    runtimes.mkdir(parents=True)
    (runtimes / "fakefork.toml").write_text(
        'name = "fakefork"\n'
        f'binary = "{fake_cli}"\n'
        'resume = ["--conversation"]\n'
        'fork_command = "/fork"\n'
        'default_state = "unknown"\n'
        'prompt = "^─{8,}\\\\n>\\\\n─{8,}"\n'
        "[[rules]]\n"
        'name = "ready"\n'
        'state = "idle"\n'
        'pattern = "\\\\? for shortcuts"\n'
        "last_lines = 5\n",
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
    app.state.forker.poll_seconds = 0.05
    client = TestClient(app)
    _, token = app.state.tokens.create("test")
    auth = {"Authorization": f"Bearer {token}"}
    try:
        parent = client.post("/v1/sessions", json={"runtime": "fakefork", "cwd": str(tmp_path)}, headers=auth).json()
        rec = app.state.sessions.record(parent["id"])
        rec.agent_id = "parent-conv"
        app.state.sessions.repo.upsert(rec)

        sample_prompt = "测试“弯引号”和‘单引号’ µ∆√"
        res = client.post(
            f"/v1/sessions/{parent['id']}/fork",
            json={"name": "forked-real", "prompt": sample_prompt},
            headers=auth,
        )
        assert res.status_code == 201, res.text
        forked = res.json()
        assert forked["fork_of"] == parent["id"]

        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            if log_file.exists():
                content = log_file.read_text(encoding="utf-8")
                if "LINE:/fork" in content and sample_prompt in content:
                    break
            time.sleep(0.1)
        content = log_file.read_text(encoding="utf-8")
        assert "ARGV:--conversation parent-conv" in content
        assert "LINE:/fork" in content
        assert f"LINE:{sample_prompt}" in content
    finally:
        app.state.forker.close()
        _drop(socket)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux /proc executable names")
def test_public_transcript_survives_cli_update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from muxtower.agents.agy_files import default_home
    from muxtower.agents.agy_processes import AgyProcesses

    monkeypatch.setenv("HOME", str(tmp_path))
    reader = AgyProcesses(default_home(), Path("/proc"), "agy", "antigravity")
    cid = str(uuid.uuid4())
    lock = reader.home / "presence" / f"{cid}.lock"
    log = reader.home / "brain" / cid / ".system_generated/logs/transcript.jsonl"
    lock.parent.mkdir(parents=True)
    log.parent.mkdir(parents=True)
    lock.touch()
    log.touch()
    binary = tmp_path / "agy"
    shutil.copyfile(sys.executable, binary)
    binary.chmod(0o700)
    socket = f"mxt-update-{uuid.uuid4().hex[:8]}"
    try:
        cmd = [
            "tmux", "-L", socket, "new-session", "-d", "-P", "-F", "#{pane_pid}", "--",
            str(binary), "-I", "-S", "-c", "import sys,time; lock=open(sys.argv[1]); time.sleep(60)", str(lock),
        ]  # fmt: skip
        pid = int(subprocess.check_output(cmd))
        deadline = time.monotonic() + 5
        while reader.transcript(pid) != str(log):
            assert time.monotonic() < deadline, "the pane never opened its lock"
            time.sleep(0.05)
        # The updater renames the old binary to `<binary>.<19-digit-ns>.old` and writes a replacement
        # binary (either keeping the `.old` backup on disk or unlinking it while the pane keeps running).
        old = tmp_path / "agy.1234567890123456789.old"
        pretend = binary.rename(old.with_name(old.name + " (deleted)"))
        assert reader.transcript(pid) is None  # a literal suffix on a linked file is not kernel evidence
        pretend.rename(old)
        assert reader.transcript(pid) is None  # without a replacement `agy` beside it, still rejected
        binary.touch()
        assert reader.transcript(pid) == str(log)  # kept `.old` backup beside replacement `agy`
        assert AgyProcesses(reader.home, reader.proc, "other", reader.runtime).transcript(pid) is None
        old.unlink()
        assert reader.transcript(pid) == str(log)  # unlinked `.old (deleted)` after cleanup
        assert AgyProcesses(reader.home, reader.proc, "other", reader.runtime).transcript(pid) is None
    finally:
        _drop(socket)


def test_cached_commands_in_live_pane(tmp_path: Path) -> None:
    """Already-running panes may invoke their original commands even after settings change."""
    import http.server
    import json
    import shlex
    import threading

    from muxtower.hooks import agy_bridge, relay

    received: list[tuple[str, object]] = []

    class Receiver(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            received.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"jsonrpc":"2.0","id":1,"result":{"tools":[]}}')

    sid = "0123456789ab"
    server = http.server.HTTPServer(("127.0.0.1", 0), Receiver)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    env = {
        "HOME": str(tmp_path),
        "PATH": os.environ["PATH"],
        "MUXTOWER_SESSION_ID": sid,
        "MUXTOWER_HOOK_TOKEN": "example",
        "MUXTOWER_MCP_TOKEN": f"session.{sid}.example",
        "MUXTOWER_HOOK_TARGET": str(tmp_path / f"{sid}.antigravity.json"),
        "MUXTOWER_MCP_URL": f"http://127.0.0.1:{server.server_port}/v1/mcp",
    }
    python = [sys.executable, "-I", "-S"]
    hook = shlex.join([*python, str(relay.RELAY), "--env", "MUXTOWER_HOOK_TARGET", "--antigravity"])
    mcp = shlex.join([*python, str(relay.RELAY.with_name("mcp_bridge.py"))])
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    event = {"hookEventName": "Stop", "content": "“中文” ‘µ∆√…·’ 👩‍💻\r\n\t\x1b[201~; /model"}
    (tmp_path / "event").write_text(json.dumps(event, ensure_ascii=False))
    (tmp_path / "request").write_text(json.dumps(request) + "\n")
    try:
        cmd = f"{hook} <event >output && {mcp} <request >reply && touch done"
        subprocess.run(
            ["tmux", "-L", socket, "-f", "/dev/null", "new-session", "-d", "-c", str(tmp_path), cmd],
            env=env,
            check=True,
        )
        deadline = time.monotonic() + 6
        while not (tmp_path / "done").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert received == [(agy_bridge.HOOK_PATH, {"hookEventName": "Stop"}), (agy_bridge.MCP_PATH, request)]
        assert json.loads((tmp_path / "output").read_text()) == {}
        assert json.loads((tmp_path / "reply").read_text())["id"] == 1
    finally:
        _drop(socket)
        server.shutdown()
        server.server_close()
        worker.join()


def test_idle_sleep_closes_the_real_pane_and_replays_only_the_new_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime, timedelta

    monkeypatch.setenv("HOME", str(tmp_path))
    socket = f"mxt-sleep-{uuid.uuid4().hex[:8]}"
    runtimes = tmp_path / "config" / "runtimes"
    runtimes.mkdir(parents=True)
    agent = tmp_path / "editor"
    agent.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$*" >> launches\n'
        'sleep 0.3\nprintf "Ready> "\n'
        'while IFS= read -r text; do printf "%s\\n" "$text" >> received; done\n'
    )
    agent.chmod(0o700)
    (runtimes / "editor.toml").write_text(
        f'name = "editor"\nbinary = "{agent}"\nresume = ["--resume"]\n'
        'prompt = "^Ready>"\nsleep_empty_box = "^Ready> *$"\ndefault_state = "idle"\n'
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
            "sessions": {"sleep_after_hours": 24},
        },
    )
    app = create_app(settings, run_loops=False)
    client = TestClient(app)
    _, token = app.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {token}"}
    try:
        created = client.post("/v1/sessions", json={"runtime": "editor", "cwd": str(tmp_path)}, headers=auth)
        assert created.is_success, created.text
        sid = created.json()["id"]
        service = app.state.sessions
        record = service.record(sid)
        record.agent_id = "kept-conversation"
        service.repo.upsert(record)
        monkeypatch.setattr(app.state.directory, "interrupted_transcript", lambda sid: str(tmp_path / "launches"))
        until = time.monotonic() + 4
        while "Ready>" not in (service.tmux.capture(record.pane) or ""):
            assert time.monotonic() < until
            time.sleep(0.05)
        app.state.monitor.tick()
        assert app.state.idle_sessions.sleep(sid, datetime.now(UTC) + timedelta(hours=25))
        assert service.tmux.pane_info(record.pane) is None
        assert app.state.recovery.check() == 0
        assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["sleeping"]
        assert not (tmp_path / "received").exists()
        sent = client.post(f"/v1/sessions/{sid}/input", headers=auth, json={"text": "new message", "enter": True})
        assert sent.status_code == 204, sent.text
        until = time.monotonic() + 3
        while not (tmp_path / "received").exists():
            assert time.monotonic() < until
            time.sleep(0.05)
        assert (tmp_path / "received").read_text().splitlines() == ["new message"]
        assert (tmp_path / "launches").read_text().splitlines() == ["", "--resume kept-conversation"]
        assert not service.record(sid).sleeping

        # Asleep again: a teammate's task wakes it too, and goes in once.
        until = time.monotonic() + 4
        while not service.record(sid).agent_id or service.tmux.capture(service.record(sid).pane) is None:
            assert time.monotonic() < until
            time.sleep(0.05)
        pane = service.record(sid).pane
        service.sleep_pane(service.record(sid))
        assert service.tmux.pane_info(pane) is None and service.record(sid).sleeping
        app.state.team_tasks.send(None, "phone", sid, "“复查” the export; then report", wait=False)
        app.state.team_tasks.deliver()
        app.state.team_tasks.deliver()
        until = time.monotonic() + 3
        while len((tmp_path / "received").read_text().splitlines()) < 2:
            assert time.monotonic() < until
            time.sleep(0.05)
        assert (tmp_path / "received").read_text().splitlines()[1:] == [
            "[muxtower task from phone (a device, not a session)] “复查” the export; then report"
        ]
        assert len((tmp_path / "launches").read_text().splitlines()) == 3
        assert not service.record(sid).sleeping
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


def test_antigravity_stopped_turn_screens_survive_a_real_pane(tmp_path: Path) -> None:
    """What Escape leaves on screen, drawn in a real pane and captured back: a stopped turn (also with a draft in
    the box) reads as ended, and the rewind menu as a dialog."""
    from muxtower.infra.tmux import TmuxCli
    from muxtower.runtimes.models import AgentState
    from muxtower.runtimes.spec import load_runtimes
    from muxtower.terminal.ports import PaneRef
    from tests import screens

    runtime = load_runtimes(None)["antigravity"]
    cases = {
        "interrupted": (screens.AGY_INTERRUPTED, AgentState.IDLE, True),
        "draft": (screens.AGY_INTERRUPTED_DRAFT, AgentState.IDLE, True),
        "rewind": (screens.AGY_REWIND, AgentState.NEEDS_ANSWER, False),
    }
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    try:
        for name, (text, state, ends_turn) in cases.items():
            shown = tmp_path / f"{name}.txt"
            shown.write_text(text)
            argv = ["sh", "-c", f"cat {shown}; exec sleep 30"]
            made = tmux.new_session(socket, name, str(tmp_path), argv, {"LANG": "C.UTF-8"}, 100, 40)
            pane = PaneRef(socket=socket, pane_id=made.pane_id)
            deadline = time.monotonic() + 5
            while "Some Model" not in (captured := tmux.capture(pane) or ""):
                assert time.monotonic() < deadline, f"{name} was never drawn"
                time.sleep(0.1)
            found = runtime.classify(captured)
            assert (found.state, found.ends_turn) == (state, ends_turn), name
    finally:
        _drop(socket)


def test_codex_drafts_and_approvals_are_told_apart_in_a_real_pane(tmp_path: Path) -> None:
    """A draft quoting Codex's own approval is never one, a real approval under the owner's message is: both as a
    real pane gives them back."""
    from muxtower.infra.tmux import TmuxCli
    from muxtower.runtimes.models import AgentState
    from muxtower.runtimes.spec import load_runtimes
    from muxtower.terminal.ports import PaneRef
    from tests import screens

    runtime = load_runtimes(None)["codex"]
    cases = {
        "draft": (screens.CODEX_FRAMED_DRAFT, AgentState.IDLE, 0),
        "numbered": (screens.CODEX_FRAMED_DRAFT.replace("› Review", "› 1. Review"), AgentState.IDLE, 0),
        "scrolled": (screens.CODEX_FRAMED_SCROLLED_DRAFT, AgentState.IDLE, 0),
        "approval": (screens.CODEX_COMMAND_UNDER_MESSAGE, AgentState.NEEDS_PERMISSION, 3),
    }
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    try:
        for name, (text, state, choices) in cases.items():
            shown = tmp_path / f"{name}.txt"
            shown.write_text(text + "drawn")
            argv = ["sh", "-c", f"cat {shown}; printf '\\r\\033[K'; touch {shown}.done; exec sleep 30"]
            made = tmux.new_session(socket, name, str(tmp_path), argv, {"LANG": "C.UTF-8"}, 60, 40)
            pane = PaneRef(socket=socket, pane_id=made.pane_id)
            deadline = time.monotonic() + 5
            while not Path(f"{shown}.done").exists() or "›" not in (captured := tmux.capture(pane) or ""):
                assert time.monotonic() < deadline, f"{name} was never drawn"
                time.sleep(0.1)
            found = runtime.classify(captured)
            assert (found.state, len(found.options), found.box_shown) == (state, choices, not choices), name
            assert bool(runtime.parse_menu(captured)) == bool(choices), name
    finally:
        _drop(socket)


@pytest.mark.parametrize("cols", [46, 120])
def test_the_model_line_of_each_agent_is_read_off_a_real_pane(tmp_path: Path, cols: int) -> None:
    from muxtower.infra.tmux import TmuxCli
    from muxtower.runtimes.spec import load_runtimes
    from muxtower.terminal.ports import PaneRef

    rule = "─" * cols
    notice = "∷ Model set to opus (claude-opus-5-6) for this session only"
    screens = {  # each as its agent draws it, wrapped by tmux in the narrow pane
        "claude-code": (f"● 好了 “done”\n\n{notice}\n\n\n{rule}\n❯ \n{rule}\n", ("claude-opus-5-6", None)),
        "codex": (f"{rule}\n› Ask\n{rule}\n  GPT-6.2-Sol medium · ~/projects/网页\n", ("GPT-6.2-Sol", "medium")),
        "antigravity": (f"{rule}\n>\n{rule}\n? for shortcuts    Gemini Carbon · high", ("Gemini Carbon", "high")),
        "opencode": (
            f"  ┃\n  ┃  Build · GPT-5.6 Terra Pro OpenAI · low\n  ╹{'▀' * 40}\n    ctrl+p commands",
            ("GPT-5.6 Terra Pro OpenAI", "low"),
        ),
    }
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    runtimes = load_runtimes(None)
    try:
        for name, (screen, expected) in screens.items():
            (tmp_path / name).write_text(screen)
            argv = ["tmux", "-L", socket, "-f", "/dev/null", "new-session", "-d", "-P", "-F", "#{pane_id}", "-s", name,
                    "-x", str(cols), "-y", "30", f"cat {tmp_path / name}; sleep 60"]  # fmt: skip
            pane = subprocess.run(argv, capture_output=True, text=True, check=True).stdout.strip()
            deadline, shown = time.monotonic() + 5, None
            while shown is None or (shown.model, shown.effort) != expected:
                assert time.monotonic() < deadline, f"{name}: {shown}"
                time.sleep(0.05)
                shown = runtimes[name].model_shown_of(TmuxCli().capture(PaneRef(socket, pane)) or "")
    finally:
        _drop(socket)


@pytest.mark.skipif(sys.platform != "linux", reason="reads process arguments from /proc")
def test_codex_fork_argument_is_the_parent_even_when_its_rollout_is_open(tmp_path: Path) -> None:
    """During a fork the process can read the parent before it opens its own rollout."""
    import sqlite3

    from muxtower.agents.codex.processes import CodexProcesses
    from tests.test_codex import THREAD, rec

    home = tmp_path / "agent"
    day = home / "sessions"
    day.mkdir(parents=True)
    parent = day / f"rollout-start-{THREAD}.jsonl"
    parent.write_text(rec("session_meta", id=THREAD))
    with sqlite3.connect(home / "state_5.sqlite") as db:
        db.execute(
            "CREATE TABLE threads(id, rollout_path, archived, cwd, originator, "
            "created_at, updated_at, first_user_message)"
        )
        db.execute("INSERT INTO threads VALUES (?,?,0,?,'codex-tui',0,0,'same')", (THREAD, str(parent), str(tmp_path)))
    binary = tmp_path / "codex"
    binary.symlink_to(sys.executable)
    (tmp_path / "fork").write_text(
        "import sys\n"
        "opened = []\n"
        "print('ready', flush=True)\n"
        "for path in sys.stdin:\n"
        "    opened.append(open(path.strip()))\n"
        "    print('opened', flush=True)\n"
    )
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = ["tmux", "-L", socket]
    try:
        pid = int(
            subprocess.check_output(
                [
                    *tmux,
                    "new-session",
                    "-d",
                    "-c",
                    str(tmp_path),
                    "-P",
                    "-F",
                    "#{pane_pid}",
                    "--",
                    str(binary),
                    "fork",
                    THREAD,
                ]
            )
        )
        reader = CodexProcesses(home, binary="codex")
        deadline = time.monotonic() + 5
        while b"ready" not in subprocess.check_output([*tmux, "capture-pane", "-p"]):
            assert time.monotonic() < deadline
            time.sleep(0.05)
        assert reader.transcript(pid) is None
        assert reader.remote_id(pid) is None
        child = day / f"rollout-next-{uuid.uuid4()}.jsonl"
        child.write_text(rec("session_meta", id=child.stem[-36:], forked_from_id=THREAD))
        for count, path in enumerate((parent, child), 1):
            subprocess.run([*tmux, "send-keys", str(path), "Enter"], check=True)
            while subprocess.check_output([*tmux, "capture-pane", "-p"]).count(b"opened") < count:
                assert time.monotonic() < deadline
                time.sleep(0.05)
            assert reader.transcript(pid) == (None if path == parent else str(child))
    finally:
        _drop(socket)


def test_antigravity_question_screen_classification_in_real_tmux(tmp_path: Path) -> None:
    """Real tmux capture-pane output for Antigravity question dialogs preceded by an earlier
    user prompt divider, at both wide desktop and narrow phone widths, plus quoted-above-idle."""
    from muxtower.infra.tmux import TmuxCli
    from muxtower.runtimes.models import AgentState
    from muxtower.runtimes.spec import load_runtimes
    from muxtower.terminal.ports import PaneRef

    runtime = load_runtimes(None)["antigravity"]
    rule_wide = "─" * 60
    rule_narrow = "─" * 44
    cases = [
        (
            "wide-q",
            200,
            40,
            f"{rule_wide}\n> 把断线关房时间改成1小时\n\n"
            "○ Thought for 10s\n● Ran (git grep timeout)\n\n"
            f"Question\n{'─' * 180}\n\n"
            "Question 1/1: 目前代码里只有一个计时器，你说的“改成 1 小时”是指哪种行为？\n\n"
            "> 1. (Recommended) 把现有的房间自动过期时长改为 1 小时\n"
            "  2. 仅新增断连 1 小时解散\n"
            "  3. Write-in...\n\n"
            "  ↑/↓ Navigate · enter Select · esc Skip\n"
            "esc to cancel                                              auto · Gemini Neon · high · ⚑ 1 needs you\n",
            AgentState.NEEDS_ANSWER,
            "question",
            3,
        ),
        (
            "narrow-q",
            45,
            40,
            f"{rule_narrow}\n> 把断线关房时间改成1小时\n\n"
            "○ Thought for 10s\n\n"
            f"Question\n{rule_narrow}\n\n"
            "Question 1/2: 目前代码里只有一个计时器，\n"
            "你说的“改成 1 小时”是指哪种行为？\n\n"
            "> 1. (Recommended) 现有过期时长\n"
            "改为 1 小时\n"
            "  2. 仅新增断连 1 小时解散\n"
            "  3. Write-in...\n\n"
            "  ↑/↓ Navigate · → Next ·\n"
            "  enter Select · esc Skip\n"
            "esc to cancel auto · Gemini\n",
            AgentState.NEEDS_ANSWER,
            "question",
            3,
        ),
        (
            "quoted-idle",
            120,
            40,
            f"Question\n{rule_wide}\n\n"
            "Question 1/1: Old quoted question?\n\n"
            "> 1. Option A\n"
            "  2. Option B\n\n"
            "  ↑/↓ Navigate · enter Select · esc Skip\n"
            "esc to cancel\n"
            f"{rule_wide}\n>\n{rule_wide}\n"
            "? for shortcuts                                      auto · Gemini Neon · high\n",
            AgentState.IDLE,
            "ready",
            0,
        ),
        (
            "padded-j-q",
            200,
            40,
            f"{rule_wide}\n> 自带 YouTube API Key（可选） 这个名字不好\n\n"
            "▸ Thought for 7s, 295 tokens\n"
            f"{' ' * 80}\n"
            f"Question\n{'─' * 180}\n{' ' * 40}\n"
            f"Question 1/1: 这个折叠项的标题你更喜欢哪一个？{' ' * 100}\n{' ' * 40}\n"
            "  1. (Recommended) YouTube 搜索密钥（可选） / YouTube search key (optional)\n"
            "  2. 高级：YouTube 搜索密钥 / Advanced: YouTube search key\n"
            f"> 3. 自定义 YouTube API Key（可选） / Custom YouTube API key (optional){' ' * 80}\n"
            "  4. 扩展 YouTube 搜索（可选） / Expand YouTube search (optional)\n"
            f"  5. Write-in...{' ' * 120}\n{' ' * 40}\n"
            f"  ↑/↓ Navigate · enter Select · esc Skip{' ' * 120}\n"
            "esc to cancel                                              auto · Gemini Neon · high · ⚑ 1 needs you\n",
            AgentState.NEEDS_ANSWER,
            "question",
            5,
        ),
    ]
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    tmux = TmuxCli()
    try:
        for name, cols, rows, screen, expected_state, expected_rule, expected_opts in cases:
            f = tmp_path / f"{name}.txt"
            f.write_text(screen)
            argv = [
                "tmux", "-L", socket, "-f", "/dev/null", "new-session", "-d", "-P", "-F", "#{pane_id}",
                "-s", name, "-x", str(cols), "-y", str(rows), f"cat {f}; sleep 60",
            ]  # fmt: skip
            pane = subprocess.run(argv, capture_output=True, text=True, check=True).stdout.strip()
            deadline = time.monotonic() + 5
            captured = ""
            while "Gemini" not in captured:
                assert time.monotonic() < deadline, f"{name}: screen never rendered: {captured!r}"
                time.sleep(0.05)
                captured = tmux.capture(PaneRef(socket, pane)) or ""
            found = runtime.classify(captured)
            assert (found.state, found.rule) == (expected_state, expected_rule), (name, found, captured)
            assert len(found.options) == expected_opts, (name, found.options)
    finally:
        _drop(socket)


def test_real_tmux_adopt_false_and_moved_window_release(tmp_path: Path) -> None:
    """Real tmux verification: `adopt = false` keeps manual shell sessions while ignoring external
    background shell sessions, and releasing an already-adopted pane (or moving a window into an `mxt-*`
    session) forgets the duplicate card without killing the running tmux pane."""
    from fastapi import FastAPI

    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    runtimes = tmp_path / "config" / "runtimes"
    runtimes.mkdir(parents=True)
    shell_toml = runtimes / "shell.toml"
    shell_toml.write_text('name = "shell"\nbinary = "sh"\nadopt = true\n')

    def make_app() -> FastAPI:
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
        return create_app(settings, run_loops=False)

    def alive_panes() -> set[str]:
        out = subprocess.run(
            ["tmux", "-L", socket, "list-panes", "-a", "-F", "#{pane_id}"],
            capture_output=True,
            text=True,
            check=True,
        )
        return set(out.stdout.splitlines())

    def wait_cmd(pane_id: str, expected: str) -> None:
        deadline = time.monotonic() + 5
        while True:
            cmd = subprocess.run(
                ["tmux", "-L", socket, "display-message", "-p", "-t", pane_id, "#{pane_current_command}"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
            if cmd == expected:
                return
            assert time.monotonic() < deadline, f"pane {pane_id} command stayed {cmd!r}, expected {expected!r}"
            time.sleep(0.05)

    try:
        # 1) Start an external background sh session while adopt=true -> it gets adopted.
        bg_argv = [
            "tmux", "-L", socket, "-f", "/dev/null",
            "new-session", "-d", "-P", "-F", "#{pane_id}", "-s", "v5watch", "sh",
        ]  # fmt: skip
        bg_pane = subprocess.run(bg_argv, capture_output=True, text=True, check=True).stdout.strip()
        wait_cmd(bg_pane, "sh")
        app1 = make_app()
        app1.state.monitor.tick()
        adopted = [r for r in app1.state.sessions.repo.list() if r.pane.pane_id == bg_pane]
        assert len(adopted) == 1

        # Also start a manually launched shell session via API, then move a second adopted window into it.
        client1 = TestClient(app1)
        _, token = app1.state.tokens.create("test")
        auth = {"Authorization": f"Bearer {token}"}
        manual = client1.post("/v1/sessions", json={"runtime": "shell", "cwd": str(tmp_path)}, headers=auth).json()
        moved_pane = subprocess.run(
            ["tmux", "-L", socket, "new-session", "-d", "-P", "-F", "#{pane_id}", "-s", "v5moved", "sh"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        wait_cmd(moved_pane, "sh")
        app1.state.monitor.tick()
        assert any(r.pane.pane_id == moved_pane for r in app1.state.sessions.repo.list())

        # Move `v5moved` into the launched `mxt-*` session: adopted card must disappear, pane stays alive.
        subprocess.run(
            ["tmux", "-L", socket, "move-window", "-s", "v5moved:0", "-t", f"{manual['tmux_session']}:51"],
            check=True,
        )
        app1.state.monitor.tick()
        assert not any(r.pane.pane_id == moved_pane for r in app1.state.sessions.repo.list())
        assert moved_pane in alive_panes()

        # 2) Switch shell.toml to adopt=false and reload daemon: `v5watch` is released, manual stays, new bg ignored.
        shell_toml.write_text('name = "shell"\nbinary = "sh"\nadopt = false\n')
        app2 = make_app()
        bg2_pane = subprocess.run(
            ["tmux", "-L", socket, "new-session", "-d", "-P", "-F", "#{pane_id}", "-s", "v5sync", "sh"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        wait_cmd(bg2_pane, "sh")
        app2.state.monitor.tick()
        ids = [r.id for r in app2.state.sessions.repo.list()]
        assert ids == [manual["id"]]
        panes_now = alive_panes()
        assert {bg_pane, bg2_pane, moved_pane, manual["tmux_pane"]}.issubset(panes_now)
    finally:
        _drop(socket)


def test_real_tmux_streaming_output_keeps_busy_until_output_finishes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real tmux PTY verification: while a pane actively streams lines of output past `busy_stale_seconds`
    without any new hook, Monitor tracks `last_changed` and keeps effective state BUSY; once output stops,
    the stale-hook timer expires to IDLE."""
    from datetime import UTC, datetime

    from muxtower.hooks.events import HookEvent, apply_event
    from muxtower.infra.tmux import TmuxCli
    from muxtower.runtimes.models import AgentState
    from muxtower.sessions.ports import SessionRecord, SessionSource

    monkeypatch.setenv("HOME", str(tmp_path))
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    rt_dir = tmp_path / "config" / "runtimes"
    rt_dir.mkdir(parents=True)
    (rt_dir / "streamer.toml").write_text(
        'name = "streamer"\nbinary = "python3"\ndefault_state = "idle"\nbusy_stale_seconds = 0.6\nprompt = "^› "\n'
    )
    script = tmp_path / "stream.py"
    script.write_text(
        "import sys, time\n"
        "for i in range(1, 7):\n"
        "    print(f'• streaming chunk {i}', flush=True)\n"
        "    time.sleep(0.2)\n"
        "print('› ready', flush=True)\n"
        "time.sleep(10)\n",
        encoding="utf-8",
    )
    tmux = TmuxCli()
    try:
        ref = tmux.new_session(socket, "stream", str(tmp_path), [sys.executable, str(script)], {}, 80, 24)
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
        svc = app.state.sessions
        monitor = app.state.monitor
        record = SessionRecord(
            id="stream000001",
            name="stream",
            runtime="streamer",
            cwd=str(tmp_path),
            source=SessionSource.ADOPTED,
            pane=ref,
            tmux_session="stream",
            hook_token_hash="",
            auto_approve=False,
            created_at=datetime.now(UTC),
        )
        svc.repo.upsert(record)
        monitor.add_viewer(record.id, 0)
        # Simulate a BUSY hook firing at t=0, with no Stop hook arriving later.
        live = svc.live_of(record.id)
        live.hook = apply_event(None, HookEvent(hook_event_name="UserPromptSubmit"))

        # Poll while the script streams for ~1.1s (> busy_stale_seconds=0.6s): must stay BUSY throughout.
        saw_chunks = 0
        deadline = time.monotonic() + 1.15
        while time.monotonic() < deadline:
            monitor.tick()
            eff = svc.effective(record)
            if live.screen and "streaming chunk" in live.screen.text:
                saw_chunks += 1
                assert eff.state == AgentState.BUSY
            time.sleep(0.15)
        assert saw_chunks >= 2

        # Once output stops at "› ready", after > busy_stale_seconds it transitions to IDLE.
        quiet_deadline = time.monotonic() + 3.0
        final_state = AgentState.BUSY
        while time.monotonic() < quiet_deadline:
            monitor.tick()
            final_state = svc.effective(record).state
            if final_state == AgentState.IDLE:
                break
            time.sleep(0.15)
        assert final_state == AgentState.IDLE
    finally:
        _drop(socket)
