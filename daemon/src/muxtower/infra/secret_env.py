"""What a pane muxtower starts runs first: `python -I -S secret_env.py <launch file> -- <agent argv…>`.

It reads the session's secrets (its hook token, its MCP token, `mcp_env` values) from the launch file the daemon
wrote for it (`sessions/launch_files.py`), removes the file, puts them in its environment and execs the agent,
which keeps its pid. So no secret is ever in an argv: tmux's `new-session -e KEY=VALUE` is one, which anyone on
the machine can read in /proc/*/cmdline.

Standard library only (run with -I -S, like `hooks/relay.py`); it never prints a value or the file's contents.
A file that is not a regular file of this user's, readable by no one else, holding a JSON object of strings is
refused: the agent does not start, and the file is removed all the same.
"""

import json
import os
import stat
import sys

REFUSED = 127
UNREADABLE = "muxtower: this session's launch file could not be read; start the session again"


def read_and_remove(path: str) -> dict[str, str]:
    """The values, the file gone: ValueError (or OSError) when it cannot be trusted."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        if os.path.lexists(path):
            os.unlink(path)  # a link in its place: never followed, never left
        raise
    try:
        info = os.fstat(fd)
        trusted = stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077
        data = b""
        while trusted and (chunk := os.read(fd, 65536)):
            data += chunk
    finally:
        os.close(fd)
        os.unlink(path)
    if not trusted:
        raise ValueError("untrusted launch file")
    values = json.loads(data)
    if not isinstance(values, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in values.items()):
        raise ValueError("not a table of strings")
    return values


def main(argv: list[str]) -> int:
    if len(argv) < 4 or argv[2] != "--":
        sys.stderr.write("usage: secret_env.py <launch file> -- <command…>\n")
        return REFUSED
    try:
        values = read_and_remove(argv[1])
    except (OSError, ValueError):
        sys.stderr.write(UNREADABLE + "\n")
        return REFUSED
    os.environ.update(values)
    try:
        os.execvp(argv[3], argv[3:])  # noqa: S606 - the agent's own argv, as the daemon built it
    except OSError as exc:
        sys.stderr.write(f"muxtower: cannot start {argv[3]}: {exc.strerror}\n")
    return REFUSED


if __name__ == "__main__":
    sys.exit(main(sys.argv))
