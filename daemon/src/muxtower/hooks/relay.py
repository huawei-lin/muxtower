"""Posts one hook event to the daemon, for the harnesses' command hooks, which hand it the event on stdin
(Claude Code, Codex). Usage: relay.py <target>, a JSON file with the url to post to, the session, its token
and a log file.

It runs for every event, so it starts in milliseconds: the standard library only, run by path with
`python -I -S`, from a copy of itself among the hook files (`install_relay`, as the guard), with this daemon's
interpreter by a path that outlives an upgrade (`stable_python`): a session started before an upgrade, even one that
removes this install (brew's), keeps its hooks. Sessions started before run the newest copy, so its contract stays
as it is: `relay.py <target>`, the event on stdin, the target file's url, session, token and log. Should it ever
change, the copy takes a new name (RELAY_COPY), and the old copy stays for the sessions that name it.
It waits for the daemon's answer, so events arrive in the order they happen, and never fails the agent: whatever
goes wrong, it prints nothing and exits 0. A daemon restarting refuses the connection for a moment: tried again for
about two seconds, then the event is let go (the screen rules see what it would have said) and a line goes to the
log. An agent shown "hook error: ECONNREFUSED" took muxtower for gone."""

import json
import os
import socket
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

TIMEOUT_SECONDS = 2  # within the 3 s Codex gives the hook
RETRIES = (0.3, 0.7, 1.0)  # seconds before each try again, while the daemon refuses the connection
RELAY = Path(__file__)
RELAY_COPY = "relay.py"  # its copy, beside the sessions' hook files; a new contract would be a new name


def install_relay(folder: Path) -> Path:
    """This relay's copy in `folder` (0600, replaced whole, never seen half written): what `relay_command` runs."""
    return write_private(folder / RELAY_COPY, RELAY.read_text(encoding="utf-8"))


def relay_command(target: Path) -> str:
    """Runs the relay's copy beside `target` (installed now), isolated and without site-packages: standard library
    only. The same for every kind of install."""
    import shlex
    import subprocess

    from muxtower.updates.install import stable_python

    argv = [stable_python(), "-I", "-S", str(install_relay(target.parent)), str(target)]
    return subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)


def relay_env_command(env_var: str, *, antigravity: bool = False) -> str:
    """Runs the relay reading its target path from `env_var` (no-op when unset)."""
    import shlex
    import subprocess

    argv = [sys.executable, "-I", "-S", str(RELAY), "--env", env_var]
    if antigravity:
        argv.append("--antigravity")
    return subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)


def write_private(path: Path, text: str) -> Path:
    """`text` in a file only this user can read from the moment it exists: made fresh at 0600 (O_EXCL, never
    a chmod after, which a loose umask would leave a moment to read it in) beside `path`, then moved over it,
    so a file already there, however loose, is replaced, never reused."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.urandom(4).hex()}")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return path


def sweep_private(folder: Path, max_age: float, now: float | None = None) -> int:
    """Removes `write_private`'s temporary files (`.<name>.<8 hex>`) older than `max_age` seconds, left by a
    write that never finished (the daemon stopped mid-way): they may hold a token. How many it removed."""
    now = time.time() if now is None else now
    removed = 0
    try:
        entries = list(folder.iterdir())
    except OSError:
        return 0
    for entry in entries:
        name, _, tail = entry.name.rpartition(".")
        if not (name.startswith(".") and len(tail) == 8 and all(c in "0123456789abcdef" for c in tail)):
            continue
        try:
            if now - entry.lstat().st_mtime > max_age:
                entry.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def write_target(path: Path, url: str, session: str, token: str) -> Path:
    """The relay's file for one session (0600: it holds the session's token)."""
    log = str(path.parent / "relay.log")
    return write_private(path, json.dumps({"url": url, "session": session, "token": token, "log": log}))


def request(target: dict[str, str], body: bytes) -> bytes:
    url = urlsplit(target["url"])
    head = (
        f"POST {url.path or '/'} HTTP/1.1\r\nHost: {url.netloc}\r\n"
        f"Authorization: Bearer {target['token']}\r\nX-Muxtower-Session: {target['session']}\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    )
    return head.encode() + body


def post(target: dict[str, str], body: bytes) -> None:
    url = urlsplit(target["url"])
    for wait in (*RETRIES, None):
        try:
            with socket.create_connection((url.hostname or "127.0.0.1", url.port or 80), TIMEOUT_SECONDS) as conn:
                conn.sendall(request(target, body))
                conn.recv(64)  # the status line: the daemon has taken it
            return
        except ConnectionRefusedError:
            if wait is None:
                raise
            time.sleep(wait)


def _antigravity_response(body: bytes) -> str:
    try:
        payload = json.loads(body)
    except ValueError:
        payload = None
    event = payload.get("hookEventName") if isinstance(payload, dict) else None
    if event in ("PreToolUse", "Stop"):
        return '{"decision": "allow"}\n'
    return "{}\n"


def main(argv: list[str]) -> None:
    target: dict[str, str] = {}
    args = argv[1:]
    antigravity = "--antigravity" in args
    args = [a for a in args if a != "--antigravity"]
    target_path: str | None = None
    if len(args) >= 2 and args[0] == "--env":
        target_path = os.environ.get(args[1]) or None
    elif args:
        target_path = args[0]
    body = b""
    try:
        body = sys.stdin.buffer.read()
        if target_path:
            with open(target_path, encoding="utf-8") as f:
                target = json.load(f)
            post(target, body)
    except Exception as exc:  # noqa: BLE001 - a hook must never stop the agent
        try:
            if log := target.get("log"):
                with open(log, "a", encoding="utf-8") as f:
                    f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {target.get('session')}: not posted: {exc!r}\n")
        except OSError:
            pass
    if antigravity:
        sys.stdout.write(_antigravity_response(body))
        sys.stdout.flush()


if __name__ == "__main__":
    main(sys.argv)
