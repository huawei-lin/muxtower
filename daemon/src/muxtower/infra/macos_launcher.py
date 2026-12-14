"""Build and maintain the headless MuxTowerAgent.app bundle on macOS.

macOS TCC attributes privacy permissions (App Data Protection, Files & Folders, etc.) to a
process tree's responsible process. Running `muxtower serve` and `tmux -L <socket> -D` as direct
children of a signed executable inside `MuxTowerAgent.app` keeps every agent and MCP subprocess
attributed to `dev.muxtower.agent` across `pipx` and Homebrew upgrades.
"""

from __future__ import annotations

import hashlib
import os
import plistlib
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BUNDLE_ID = "dev.muxtower.agent"
APP_NAME = "MuxTowerAgent"
EXECUTABLE_NAME = "muxtower-launcher"
LAUNCHER_VERSION = "1"
DEFAULT_SIGN_IDENTITY = "-"

# Pure POSIX C launcher: spawns its target as a direct child and stays alive to keep the macOS TCC
# responsible-process chain anchored to MuxTowerAgent.app (never execs over itself).
LAUNCHER_C_SOURCE = r"""
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

static volatile sig_atomic_t g_child_pid = 0;
static volatile sig_atomic_t g_stop_requested = 0;
static volatile sig_atomic_t g_ignore_hup = 0;

static void on_signal(int sig) {
    if (sig == SIGHUP && g_ignore_hup) {
        return;
    }
    if (sig == SIGTERM || sig == SIGINT) {
        g_stop_requested = 1;
    }
    pid_t pid = (pid_t)g_child_pid;
    if (pid > 0) {
        kill(pid, sig);
    }
}

static void install_signal_handlers(void) {
    signal(SIGPIPE, SIG_IGN);
    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = on_signal;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0; /* let signals interrupt sleep/waitpid */
    sigaction(SIGTERM, &sa, NULL);
    sigaction(SIGINT, &sa, NULL);
    sigaction(SIGHUP, &sa, NULL);
}

static int wait_child(pid_t pid) {
    int status = 0;
    for (;;) {
        pid_t rc = waitpid(pid, &status, 0);
        if (rc == pid) {
            break;
        }
        if (rc < 0 && errno == EINTR) {
            continue;
        }
        return 1;
    }
    if (WIFEXITED(status)) {
        return WEXITSTATUS(status);
    }
    if (WIFSIGNALED(status)) {
        return 128 + WTERMSIG(status);
    }
    return 1;
}

static int run_supervised(char *const argv[]) {
    pid_t pid = 0;
    int err = posix_spawnp(&pid, argv[0], NULL, NULL, argv, environ);
    if (err != 0) {
        fprintf(stderr, "muxtower-launcher: failed to spawn %s: %s\n", argv[0], strerror(err));
        return 127;
    }
    g_child_pid = (sig_atomic_t)pid;
    if (g_stop_requested) {
        kill(pid, SIGTERM);
    }
    int code = wait_child(pid);
    g_child_pid = 0;
    return code;
}

static int tmux_server_alive(const char *tmux_bin, const char *socket_name) {
    char *probe[8];
    int idx = 0;
    probe[idx++] = (char *)tmux_bin;
    if (strcmp(socket_name, "default") != 0) {
        probe[idx++] = "-L";
        probe[idx++] = (char *)socket_name;
    }
    probe[idx++] = "display-message";
    probe[idx++] = "-p";
    probe[idx++] = "#{pid}";
    probe[idx] = NULL;

    posix_spawn_file_actions_t actions;
    if (posix_spawn_file_actions_init(&actions) != 0) {
        return 0;
    }
    posix_spawn_file_actions_addopen(&actions, STDIN_FILENO, "/dev/null", O_RDONLY, 0);
    posix_spawn_file_actions_addopen(&actions, STDOUT_FILENO, "/dev/null", O_WRONLY, 0);
    posix_spawn_file_actions_addopen(&actions, STDERR_FILENO, "/dev/null", O_WRONLY, 0);

    pid_t pid = 0;
    int err = posix_spawnp(&pid, tmux_bin, &actions, NULL, probe, environ);
    posix_spawn_file_actions_destroy(&actions);
    if (err != 0) {
        return 0;
    }
    return wait_child(pid) == 0;
}

static int run_tmux_server(const char *tmux_bin, const char *socket_name) {
    g_ignore_hup = 1;
    if (tmux_server_alive(tmux_bin, socket_name)) {
        fprintf(
            stderr,
            "muxtower-launcher: existing tmux server on socket '%s'; waiting for it to exit before taking over\n",
            socket_name
        );
        fflush(stderr);
        while (!g_stop_requested && tmux_server_alive(tmux_bin, socket_name)) {
            sleep(5);
        }
        if (g_stop_requested) {
            return 0;
        }
    }

    char *argv[6];
    int idx = 0;
    argv[idx++] = (char *)tmux_bin;
    if (strcmp(socket_name, "default") != 0) {
        argv[idx++] = "-L";
        argv[idx++] = (char *)socket_name;
    }
    argv[idx++] = "-D";
    argv[idx] = NULL;
    return run_supervised(argv);
}

int main(int argc, char *argv[]) {
    install_signal_handlers();

    if (argc == 4 && strcmp(argv[1], "--tmux-server") == 0) {
        return run_tmux_server(argv[2], argv[3]);
    }

    int start = 1;
    if (argc >= 2 && strcmp(argv[1], "--") == 0) {
        start = 2;
    }
    if (argc <= start) {
        fprintf(stderr, "usage: muxtower-launcher -- <command> [args...] | --tmux-server <tmux> <socket>\n");
        return 2;
    }

    setenv("MUXTOWER_MACOS_AGENT", "1", 1);
    return run_supervised(&argv[start]);
}
"""


class AgentAppError(RuntimeError):
    """Raised when building or signing MuxTowerAgent.app fails."""


@dataclass(frozen=True)
class AgentAppResult:
    app_path: Path
    executable_path: Path
    rebuilt: bool
    launcher_hash: str


def app_bundle_path(home: Path | None = None) -> Path:
    base = home or Path.home()
    return base / "Library" / "Application Support" / "muxtower" / f"{APP_NAME}.app"


def launcher_hash() -> str:
    payload = "\n".join((BUNDLE_ID, APP_NAME, EXECUTABLE_NAME, LAUNCHER_VERSION, LAUNCHER_C_SOURCE))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def info_plist_data(digest: str | None = None) -> dict[str, Any]:
    return {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleDisplayName": APP_NAME,
        "CFBundleExecutable": EXECUTABLE_NAME,
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": APP_NAME,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": f"{LAUNCHER_VERSION}.0",
        "CFBundleVersion": LAUNCHER_VERSION,
        "LSUIElement": True,
        "MuxTowerLauncherHash": digest or launcher_hash(),
    }


def is_agent_app_current(
    app_path: Path,
    *,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> bool:
    """Whether `app_path` already contains a valid signed launcher matching the current source hash."""
    exe = app_path / "Contents" / "MacOS" / EXECUTABLE_NAME
    plist_path = app_path / "Contents" / "Info.plist"
    if not (exe.is_file() and os.access(exe, os.X_OK) and plist_path.is_file()):
        return False
    try:
        with plist_path.open("rb") as fh:
            info = plistlib.load(fh)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return False
    if info.get("CFBundleIdentifier") != BUNDLE_ID or info.get("MuxTowerLauncherHash") != launcher_hash():
        return False
    codesign = shutil.which("codesign") or "/usr/bin/codesign"
    try:
        verified = run([codesign, "--verify", "--strict", str(app_path)], capture_output=True, text=True, check=False)
    except OSError:
        return False
    return verified.returncode == 0


def ensure_agent_app(
    app_path: Path | None = None,
    *,
    force: bool = False,
    sign_identity: str = DEFAULT_SIGN_IDENTITY,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> AgentAppResult:
    """Ensure `MuxTowerAgent.app` exists and is signed without overwriting an up-to-date binary."""
    target = app_path or app_bundle_path()
    digest = launcher_hash()
    executable = target / "Contents" / "MacOS" / EXECUTABLE_NAME
    if not force and is_agent_app_current(target, run=run):
        return AgentAppResult(app_path=target, executable_path=executable, rebuilt=False, launcher_hash=digest)

    clang = shutil.which("clang") or "/usr/bin/clang"
    codesign = shutil.which("codesign") or "/usr/bin/codesign"
    target.parent.mkdir(parents=True, exist_ok=True)

    staging_root = Path(tempfile.mkdtemp(prefix=f".{APP_NAME}.tmp.", dir=target.parent))
    try:
        staged_app = staging_root / f"{APP_NAME}.app"
        macos_dir = staged_app / "Contents" / "MacOS"
        macos_dir.mkdir(parents=True, exist_ok=True)
        src_path = staging_root / f"{EXECUTABLE_NAME}.c"
        src_path.write_text(LAUNCHER_C_SOURCE, encoding="utf-8")
        staged_exe = macos_dir / EXECUTABLE_NAME

        try:
            compiled = run(
                [clang, "-O2", "-Wall", "-Wextra", "-o", str(staged_exe), str(src_path)],
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as exc:
            raise AgentAppError(
                f"clang is required to build {APP_NAME}.app (run `xcode-select --install`): {exc}"
            ) from exc
        if compiled.returncode != 0:
            detail = (compiled.stderr or compiled.stdout).strip()
            missing_clt = "xcode" in detail.lower()
            hint = " (run `xcode-select --install` if Command Line Tools are missing)" if missing_clt else ""
            raise AgentAppError(f"failed to compile {EXECUTABLE_NAME}{hint}: {detail}")

        staged_exe.chmod(0o755)
        with (staged_app / "Contents" / "Info.plist").open("wb") as fh:
            plistlib.dump(info_plist_data(digest), fh, sort_keys=True)

        try:
            signed = run(
                [codesign, "--force", "--sign", sign_identity, "--identifier", BUNDLE_ID, str(staged_app)],
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as exc:
            raise AgentAppError(f"codesign failed for {APP_NAME}.app: {exc}") from exc
        if signed.returncode != 0:
            detail = (signed.stderr or signed.stdout).strip()
            raise AgentAppError(f"codesign failed for {APP_NAME}.app: {detail}")

        backup = staging_root / f"{APP_NAME}.prev.app"
        if target.exists():
            os.replace(target, backup)
        try:
            os.replace(staged_app, target)
        except OSError:
            if backup.exists() and not target.exists():
                os.replace(backup, target)
            raise
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)

    return AgentAppResult(app_path=target, executable_path=executable, rebuilt=True, launcher_hash=digest)
