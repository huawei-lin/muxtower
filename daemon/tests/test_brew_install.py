"""A Homebrew install (docs/release.md › Homebrew): told apart from the pip install brew's pip makes it look like,
updated by hand with brew's command and never from the app or by a node, and whatever outlives the daemon (hook
commands) names it through brew's `opt` path, which outlives the keg an upgrade removes at once. The relay runs from
its own copy among the hook files, for every kind of install."""

import os
import shlex
import socket
import stat
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from muxtower.concierge import stamp
from muxtower.hooks import guard, relay
from muxtower.nodes.update import Updater
from muxtower.updates import install as install_module
from muxtower.updates.eligible import eligibility
from muxtower.updates.install import BREW_COMMAND, Install, brew_prefix, detect
from muxtower.updates.models import InstallKind


def _keg(root: Path, receipt: bool = True) -> Path:
    """`<root>/Cellar/muxtower/0.1.338/libexec`, and `<root>/opt/muxtower` pointing at the keg, as brew lays them."""
    keg = root / "Cellar" / "muxtower" / "0.1.338"
    (keg / "libexec" / "bin").mkdir(parents=True)
    if receipt:
        (keg / "INSTALL_RECEIPT.json").write_text("{}")
    (root / "opt").mkdir()
    (root / "opt" / "muxtower").symlink_to(keg)
    return keg / "libexec"


def test_a_keg_is_brew_whatever_its_installer_file_says(tmp_path: Path) -> None:
    env = _keg(tmp_path)
    found = detect(str(env), str(env / "bin" / "python"), "pip")  # brew's pip writes INSTALLER = pip
    assert found == Install(InstallKind.BREW, ["brew update && brew upgrade muxtower"])
    assert found.stable_python == str(tmp_path / "opt" / "muxtower" / "libexec" / "bin" / "python")
    assert found.python == str(env / "bin" / "python")
    # reached through the opt link, as a service started from `opt/muxtower/bin/muxtower` is
    via_opt = detect(str(tmp_path / "opt" / "muxtower" / "libexec"), "/x/python", "pip")
    assert via_opt.kind == InstallKind.BREW and via_opt.stable_python == found.stable_python


def test_only_a_muxtower_keg_with_brew_s_receipt_is_brew(tmp_path: Path) -> None:
    assert brew_prefix(str(_keg(tmp_path / "a", receipt=False))) is None
    other = tmp_path / "b" / "Cellar" / "other" / "1.0" / "libexec"
    other.mkdir(parents=True)
    (other.parent / "INSTALL_RECEIPT.json").write_text("{}")
    assert brew_prefix(str(other)) is None
    venv = tmp_path / "venv"
    venv.mkdir()
    plain = detect(str(venv), "/srv/env/bin/python", "pip")
    assert plain.kind == InstallKind.PIP and plain.stable_python == "/srv/env/bin/python"


def test_the_hub_never_updates_a_brew_install_and_says_brew_s_command_and_the_restart() -> None:
    found = eligibility(
        Install(InstallKind.BREW, [BREW_COMMAND], prefix="/opt/homebrew/Cellar/muxtower/1/libexec", python="/p"),
        base_prefix="/opt/homebrew/opt/python@3.14",
        environ={},
        exists=lambda _: False,
        writable=lambda _: True,  # brew's Cellar is the user's own on macOS: still never
        system="posix",
    )
    assert found.tool is None and found.cannot is not None
    assert BREW_COMMAND in found.cannot and "restart" in found.cannot


def test_a_brew_node_never_installs_and_says_brew_s_command(monkeypatch: pytest.MonkeyPatch) -> None:
    updater = Updater("always", version="0.1.0")
    updater.source, updater.brew = False, True
    updater.hub = "0.1.338"
    now = [0.0]
    updater.clock = lambda: now[0]
    ran: list[object] = []
    updater.run = lambda *a, **k: ran.append(a)  # type: ignore[assignment,return-value]
    for later in (0.0, 61.0, 181.0, 421.0, 1021.0, 1621.0):  # through the not-on-the-index retries and after
        now[0] = later
        assert updater.refused() is None and updater.heard() is None
    assert ran == []  # nothing pip-installs into the keg, ever
    assert BREW_COMMAND in updater.advice() and "restart" in updater.advice()
    updater.brew = False
    assert updater.refused() == "0.1.338"  # the same node off brew would install it


# --- the relay's copy -------------------------------------------------------------------------------


def test_the_relay_runs_from_its_copy_with_the_stable_interpreter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(install_module, "stable_python", lambda: "/opt/homebrew/opt/muxtower/libexec/bin/python")
    target = relay.write_target(tmp_path / "hooks" / "s1.relay.json", "http://127.0.0.1:1/v1/hooks/x", "s1", "t")
    argv = shlex.split(relay.relay_command(target))
    copy = tmp_path / "hooks" / relay.RELAY_COPY
    assert argv == ["/opt/homebrew/opt/muxtower/libexec/bin/python", "-I", "-S", str(copy), str(target)]
    assert copy.read_text() == relay.RELAY.read_text()
    assert stat.S_IMODE(copy.stat().st_mode) == 0o600  # written whole, never readable by others
    assert not [p for p in copy.parent.iterdir() if p.name.startswith(".")]  # no temporary file left


def test_a_copy_already_there_is_replaced_whole(tmp_path: Path) -> None:
    folder = tmp_path / "hooks"
    folder.mkdir()
    (folder / relay.RELAY_COPY).write_text("# an older relay")
    os.chmod(folder / relay.RELAY_COPY, 0o644)
    relay.relay_command(relay.write_target(folder / "s2.relay.json", "http://127.0.0.1:1/", "s2", "t"))
    assert (folder / relay.RELAY_COPY).read_text() == relay.RELAY.read_text()
    assert stat.S_IMODE((folder / relay.RELAY_COPY).stat().st_mode) == 0o600


def test_the_copy_posts_the_event_under_I_and_S_away_from_this_install(tmp_path: Path) -> None:  # noqa: N802
    got: list[tuple[str | None, bytes]] = []

    class Hooks(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            got.append((self.headers["X-Muxtower-Session"], self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_: object) -> None:
            pass

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = HTTPServer(("127.0.0.1", port), Hooks)
    threading.Thread(target=server.handle_request, daemon=True).start()
    folder = tmp_path / "hooks"
    target = relay.write_target(folder / "s3.relay.json", f"http://127.0.0.1:{port}/v1/hooks/x", "s3", "t")
    argv = shlex.split(relay.relay_command(target))
    assert argv[0] == sys.executable  # not brew: the interpreter itself
    event = b'{"hook_event_name": "Stop"}'
    # from an empty folder, with no PYTHON* variables: the copy needs nothing of this install
    done = subprocess.run(argv, input=event, capture_output=True, cwd=tmp_path, env={}, timeout=20, check=False)  # noqa: S603
    server.server_close()
    assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
    assert got == [("s3", event)]


# --- the guard and the concierge's stamp ------------------------------------------------------------


def test_the_guard_runs_with_the_stable_interpreter_and_the_stamp_holds(monkeypatch: pytest.MonkeyPatch) -> None:
    before = stamp.guard_shape()
    opt = "/opt/homebrew/opt/muxtower/libexec/bin/python"
    monkeypatch.setattr(install_module, "stable_python", lambda: opt)
    command = guard.guard_command(Path("/hooks/s1.guard.json"))
    assert command.startswith(f"p={opt}; ")
    # the stamp is about the command's shape, not the interpreter's path: a brew install relaunches nothing
    assert stamp.guard_shape() == before
