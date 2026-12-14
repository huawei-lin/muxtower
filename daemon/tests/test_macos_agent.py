"""Tests for MuxTowerAgent.app generation, macOS LaunchAgents, CLI install, and tmux -D fallback."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import pytest

from muxtower.cli import daemon as cli_daemon
from muxtower.cli import main as cli_main
from muxtower.infra import macos_launcher, macos_service, tmux
from muxtower.infra.macos_launcher import (
    BUNDLE_ID,
    EXECUTABLE_NAME,
    LAUNCHER_C_SOURCE,
    AgentAppError,
    ensure_agent_app,
    launcher_hash,
)
from muxtower.infra.macos_service import (
    DAEMON_LABEL,
    PRIVACY_HINT,
    TMUX_LABEL,
    install_macos_service,
    merge_path,
)
from muxtower.infra.tmux import TmuxCli

# ruff: noqa: S603, S607 - tests invoke local tmux/ps/cc with fixed argv


def _fake_compiler_and_codesign(calls: list[list[str]], *, fail_verify: bool = False) -> Any:
    def _run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        prog = Path(cmd[0]).name
        if prog == "clang":
            out_path = Path(cmd[cmd.index("-o") + 1])
            out_path.write_bytes(b"#!/bin/sh\necho fake-launcher\n")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if prog == "codesign":
            if "--verify" in cmd:
                return subprocess.CompletedProcess(cmd, 1 if fail_verify else 0, "", "")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    return _run


def test_ensure_agent_app_builds_once_and_skips_unchanged_rebuild(tmp_path: Path) -> None:
    app_path = tmp_path / "Library" / "Application Support" / "muxtower" / "MuxTowerAgent.app"
    calls: list[list[str]] = []
    runner = _fake_compiler_and_codesign(calls)

    first = ensure_agent_app(app_path, run=runner)
    assert first.rebuilt is True
    assert first.executable_path == app_path / "Contents" / "MacOS" / EXECUTABLE_NAME
    assert first.executable_path.is_file()
    assert os.access(first.executable_path, os.X_OK)
    with (app_path / "Contents" / "Info.plist").open("rb") as fh:
        info = plistlib.load(fh)
    assert info["CFBundleIdentifier"] == BUNDLE_ID
    assert info["LSUIElement"] is True
    assert info["CFBundleExecutable"] == EXECUTABLE_NAME
    assert info["MuxTowerLauncherHash"] == launcher_hash()
    assert any(Path(c[0]).name == "clang" for c in calls)
    assert any(Path(c[0]).name == "codesign" and "--sign" in c for c in calls)

    inode_before = first.executable_path.stat().st_ino
    calls.clear()

    second = ensure_agent_app(app_path, run=runner)
    assert second.rebuilt is False
    assert second.executable_path.stat().st_ino == inode_before
    assert not any(Path(c[0]).name == "clang" for c in calls)
    assert [Path(c[0]).name for c in calls] == ["codesign"]
    assert "--verify" in calls[0]

    calls.clear()
    forced = ensure_agent_app(app_path, force=True, sign_identity="My Cert", run=runner)
    assert forced.rebuilt is True
    assert any(Path(c[0]).name == "clang" for c in calls)
    sign_cmd = next(c for c in calls if Path(c[0]).name == "codesign" and "--sign" in c)
    assert sign_cmd[sign_cmd.index("--sign") + 1] == "My Cert"


def test_ensure_agent_app_rebuilds_when_signature_verification_fails(tmp_path: Path) -> None:
    app_path = tmp_path / "MuxTowerAgent.app"
    calls: list[list[str]] = []
    ensure_agent_app(app_path, run=_fake_compiler_and_codesign(calls))

    calls.clear()
    res = ensure_agent_app(app_path, run=_fake_compiler_and_codesign(calls, fail_verify=True))
    assert res.rebuilt is True
    assert any(Path(c[0]).name == "clang" for c in calls)


def test_ensure_agent_app_preserves_existing_bundle_when_compile_fails(tmp_path: Path) -> None:
    app_path = tmp_path / "MuxTowerAgent.app"
    ensure_agent_app(app_path, run=_fake_compiler_and_codesign([]))
    exe = app_path / "Contents" / "MacOS" / EXECUTABLE_NAME
    original = exe.read_bytes()

    def _fail_clang(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if Path(cmd[0]).name == "clang":
            return subprocess.CompletedProcess(cmd, 1, "", "xcode-select: error")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with pytest.raises(AgentAppError, match="xcode-select --install"):
        ensure_agent_app(app_path, force=True, run=_fail_clang)
    assert exe.read_bytes() == original


def test_merge_path_preserves_custom_entries_without_duplicates(tmp_path: Path) -> None:
    merged = merge_path(
        "/custom/bin:/opt/homebrew/bin",
        "/opt/homebrew/bin:/other/bin:/usr/bin",
        tmp_path,
    )
    parts = merged.split(":")
    assert parts[:3] == [str(tmp_path / ".local" / "bin"), "/opt/homebrew/bin", "/usr/local/bin"]
    assert "/custom/bin" in parts
    assert "/other/bin" in parts
    assert len(parts) == len(set(parts))


def test_install_macos_service_writes_plists_and_handles_legacy_tmux(tmp_path: Path) -> None:
    calls: list[list[str]] = []
    loaded: set[str] = set()
    tmux_state = {"alive": True, "panes": 2, "ppid": 1, "parent_comm": "/sbin/launchd"}

    def _run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        prog = Path(cmd[0]).name
        if prog == "clang":
            out = Path(cmd[cmd.index("-o") + 1])
            out.write_bytes(b"launcher")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if prog == "codesign":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if prog == "tmux":
            if "display-message" in cmd:
                rc = 0 if tmux_state["alive"] else 1
                out = "4321\n" if tmux_state["alive"] else ""
                return subprocess.CompletedProcess(cmd, rc, out, "")
            if "list-panes" in cmd:
                body = "\n".join(f"%{i}" for i in range(tmux_state["panes"])) + "\n" if tmux_state["panes"] else ""
                return subprocess.CompletedProcess(cmd, 0 if tmux_state["panes"] else 1, body, "")
            if "kill-server" in cmd:
                tmux_state["alive"] = False
                tmux_state["panes"] = 0
                return subprocess.CompletedProcess(cmd, 0, "", "")
        if prog == "ps":
            if "ppid=" in cmd:
                return subprocess.CompletedProcess(cmd, 0, f"{tmux_state['ppid']}\n", "")
            return subprocess.CompletedProcess(cmd, 0, f"{tmux_state['parent_comm']}\n", "")
        if prog == "launchctl":
            action = cmd[1]
            if action == "print":
                return subprocess.CompletedProcess(cmd, 0 if cmd[2] in loaded else 113, "", "")
            if action == "bootout":
                loaded.discard(cmd[2])
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if action == "bootstrap":
                label = Path(cmd[3]).stem
                loaded.add(f"{cmd[2]}/{label}")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if action == "kickstart":
                return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    res = install_macos_service(
        muxtower_bin="/Users/dev/.local/bin/muxtower",
        tmux_bin="/opt/homebrew/bin/tmux",
        tmux_socket="muxtower",
        home=tmp_path,
        uid=501,
        env={"PATH": "/opt/homebrew/bin:/usr/bin"},
        run=_run,
        sleep=lambda _: None,
    )
    assert res.app.rebuilt is True
    assert res.legacy_tmux_stopped is False
    assert res.legacy_tmux_warning is not None and "2 active panes" in res.legacy_tmux_warning
    assert res.daemon_reloaded is True
    assert res.tmux_reloaded is True

    with res.daemon_plist.open("rb") as fh:
        daemon_plist = plistlib.load(fh)
    with res.tmux_plist.open("rb") as fh:
        tmux_plist = plistlib.load(fh)

    launcher = str(res.app.executable_path)
    assert daemon_plist["Label"] == DAEMON_LABEL
    assert daemon_plist["AssociatedBundleIdentifiers"] == BUNDLE_ID
    assert daemon_plist["ProgramArguments"] == [launcher, "--", "/Users/dev/.local/bin/muxtower", "serve"]
    assert tmux_plist["Label"] == TMUX_LABEL
    assert tmux_plist["AssociatedBundleIdentifiers"] == BUNDLE_ID
    assert tmux_plist["ProgramArguments"] == [launcher, "--tmux-server", "/opt/homebrew/bin/tmux", "muxtower"]

    # Second run when tmux is already managed: does NOT rebuild app and does NOT reload dev.muxtower.tmux.
    tmux_state["ppid"] = 999
    tmux_state["parent_comm"] = launcher
    calls.clear()
    res2 = install_macos_service(
        muxtower_bin="/Users/dev/.local/bin/muxtower",
        tmux_bin="/opt/homebrew/bin/tmux",
        tmux_socket="muxtower",
        home=tmp_path,
        uid=501,
        env={"PATH": "/opt/homebrew/bin:/usr/bin"},
        run=_run,
        sleep=lambda _: None,
    )
    assert res2.app.rebuilt is False
    assert res2.tmux_reloaded is False
    assert res2.daemon_reloaded is True
    assert res2.legacy_tmux_warning is None
    assert any(c[:3] == ["launchctl", "kickstart", "-k"] and DAEMON_LABEL in c[3] for c in calls)
    assert not any(c[:2] == ["launchctl", "bootout"] and TMUX_LABEL in c[2] for c in calls)

    # Unmanaged empty server is stopped automatically.
    tmux_state.update({"alive": True, "panes": 0, "ppid": 1, "parent_comm": "/sbin/launchd"})
    res3 = install_macos_service(
        muxtower_bin="/Users/dev/.local/bin/muxtower",
        tmux_bin="/opt/homebrew/bin/tmux",
        tmux_socket="muxtower",
        home=tmp_path,
        uid=501,
        env={"PATH": "/opt/homebrew/bin:/usr/bin"},
        run=_run,
        sleep=lambda _: None,
    )
    assert res3.legacy_tmux_stopped is True
    assert res3.legacy_tmux_warning is None


def test_cli_daemon_install_non_macos_returns_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli_daemon.sys, "platform", "linux")
    with pytest.raises(SystemExit) as exited:
        cli_main.main(["daemon", "install"])
    assert exited.value.code == 1
    assert "only supported on macOS" in capsys.readouterr().err


def test_cli_daemon_install_macos_prints_privacy_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(cli_daemon.sys, "platform", "darwin")
    monkeypatch.setattr(cli_daemon, "_resolve_tmux_bin", lambda: "/opt/homebrew/bin/tmux")
    monkeypatch.setattr(cli_daemon, "_resolve_muxtower_bin", lambda: str(tmp_path / ".local" / "bin" / "muxtower"))

    def _fake_install(**kwargs: Any) -> macos_service.ServiceInstallResult:
        app = macos_launcher.AgentAppResult(
            app_path=tmp_path / "MuxTowerAgent.app",
            executable_path=tmp_path / "MuxTowerAgent.app" / "Contents" / "MacOS" / EXECUTABLE_NAME,
            rebuilt=True,
            launcher_hash=launcher_hash(),
        )
        return macos_service.ServiceInstallResult(
            app=app,
            daemon_plist=tmp_path / f"{DAEMON_LABEL}.plist",
            tmux_plist=tmp_path / f"{TMUX_LABEL}.plist",
            daemon_reloaded=True,
            tmux_reloaded=True,
            legacy_tmux_stopped=False,
            legacy_tmux_warning=None,
        )

    monkeypatch.setattr(cli_daemon, "install_macos_service", _fake_install)
    with pytest.raises(SystemExit) as exited:
        cli_main.main(["daemon", "install"])
    assert exited.value.code == 0
    out = capsys.readouterr().out
    assert PRIVACY_HINT in out


def test_tmux_macos_foreground_fallback_keeps_server_as_direct_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    if shutil.which("tmux") is None:
        pytest.skip("tmux not installed")
    socket = f"mxt-fg-{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(tmux.sys, "platform", "darwin")
    monkeypatch.setenv("MUXTOWER_MACOS_AGENT", "1")
    monkeypatch.setattr(tmux, "own_scope", lambda: [])
    cli = TmuxCli()
    try:
        pane = cli.new_session(socket, "fg-test", "/", ["sleep", "30"], {}, 80, 24)
        server = cli.server_id(socket)
        assert server is not None
        server_pid = int(server.split(":")[0])
        ppid = int(subprocess.check_output(["ps", "-o", "ppid=", "-p", str(server_pid)], text=True).strip())
        assert ppid == os.getpid()
        assert pane.pane_id.startswith("%")
    finally:
        subprocess.run(["tmux", "-L", socket, "kill-server"], capture_output=True)
        for proc in cli._foreground_servers:
            proc.wait(timeout=5)
        tmpdir = Path(os.environ.get("TMUX_TMPDIR", "/tmp")) / f"tmux-{os.getuid()}"  # noqa: S108
        (tmpdir / socket).unlink(missing_ok=True)


def test_launcher_c_source_compiles_and_supervises_child_and_tmux(tmp_path: Path) -> None:
    compiler = shutil.which("clang") or shutil.which("cc") or shutil.which("gcc")
    if compiler is None:
        pytest.skip("no C compiler available")
    src = tmp_path / "muxtower-launcher.c"
    exe = tmp_path / "muxtower-launcher"
    src.write_text(LAUNCHER_C_SOURCE, encoding="utf-8")
    subprocess.run([compiler, "-O2", "-Wall", "-Wextra", "-o", str(exe), str(src)], check=True)

    # Generic supervisor mode sets MUXTOWER_MACOS_AGENT=1 and stays parent of its child.
    out = subprocess.check_output(
        [
            str(exe),
            "--",
            sys.executable,
            "-c",
            "import os; print(os.getppid(), os.environ.get('MUXTOWER_MACOS_AGENT'))",
        ],
        text=True,
    ).strip()
    ppid_str, marker = out.split()
    assert int(ppid_str) > 1
    assert marker == "1"

    # --tmux-server mode keeps tmux -D as direct child of muxtower-launcher.
    if shutil.which("tmux") is None:
        return
    socket = f"mxt-c-{uuid.uuid4().hex[:8]}"
    launcher_proc = subprocess.Popen(
        [str(exe), "--tmux-server", shutil.which("tmux") or "tmux", socket],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 5.0
        server_pid: int | None = None
        while time.monotonic() < deadline:
            res = subprocess.run(
                ["tmux", "-L", socket, "display-message", "-p", "#{pid}"],
                capture_output=True,
                text=True,
            )
            if res.returncode == 0 and res.stdout.strip().isdigit():
                server_pid = int(res.stdout.strip())
                break
            time.sleep(0.05)
        assert server_pid is not None
        ppid = int(subprocess.check_output(["ps", "-o", "ppid=", "-p", str(server_pid)], text=True).strip())
        assert ppid == launcher_proc.pid
    finally:
        launcher_proc.terminate()
        launcher_proc.wait(timeout=5)
        subprocess.run(["tmux", "-L", socket, "kill-server"], capture_output=True)
        tmpdir = Path(os.environ.get("TMUX_TMPDIR", "/tmp")) / f"tmux-{os.getuid()}"  # noqa: S108
        (tmpdir / socket).unlink(missing_ok=True)
