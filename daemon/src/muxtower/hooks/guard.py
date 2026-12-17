"""The concierge's tool guard: a PreToolUse command hook that lets a tool call go on only when the tool is one the
concierge may use (muxtower's MCP tools, and a reviewed few of the agent's own), and blocks every other, whatever
else the agent was given: a permission mode that asks nothing, allow rules, plugins, a browser integration,
connectors. Usage: guard.py <file>, a JSON file holding {"allowed": [names, or prefixes ending in "*"]}; the
event comes on stdin.

It decides here, from that file, without the daemon, so the daemon being away never lets a call through. It fails
closed: anything that goes wrong (no file, an event it cannot read) blocks the call, and its command line turns
any other exit, the interpreter's own included, into a block too (`guard_command`). It runs from a copy of
itself among the hook files (`install_guard`), so an upgrade that moves this install does not leave it unable to
run. Blocking is exit code 2 with the reason on stderr, which the agent is shown. The standard library only, run by
path with `python -I -S`."""

import json
import os
import sys
from pathlib import Path

GUARD = Path(__file__)
GUARD_COPY = "guard.py"  # its copy, in the folder of the sessions' hook files
BLOCK = 2  # the exit code that blocks a PreToolUse call (Claude Code's hooks)


def guard_command(target: Path) -> str:
    """Runs the guard from its own copy beside `target` (`install_guard`), never from this install, with this
    daemon's Python while it is there (`stable_python`: brew's `opt` path, which outlives an upgrade), else
    `python3` (an upgrade may move or remove either: a new Python, a rebuilt environment); any exit but "go on"
    (0) becomes a block (2), so a guard that cannot run blocks too."""
    import shlex
    import subprocess

    from muxtower.updates.install import stable_python

    copy = target.parent / GUARD_COPY
    if os.name == "nt":
        return subprocess.list2cmdline([stable_python(), "-I", "-S", str(copy), str(target)])
    python, script, given = (shlex.quote(str(p)) for p in (stable_python(), copy, target))
    return f'p={python}; [ -x "$p" ] || p=python3; "$p" -I -S {script} {given} || exit {BLOCK}'


def install_guard(folder: Path) -> Path:
    """This guard's copy in `folder` (0600, replaced whole): what `guard_command` runs, so an upgrade that
    moves this install leaves a running concierge guarded, not blocked."""
    from muxtower.hooks.relay import write_private

    return write_private(folder / GUARD_COPY, GUARD.read_text(encoding="utf-8"))


def allowed(name: str, patterns: list[str]) -> bool:
    return any(name == p or (p.endswith("*") and name.startswith(p[:-1])) for p in patterns)


def decide(target_file: str, event: bytes) -> str | None:
    """None: the call may go on; else why it is blocked."""
    try:
        with open(target_file, encoding="utf-8") as f:
            patterns = json.load(f)["allowed"]
        name = json.loads(event)["tool_name"]
        if not isinstance(name, str) or not isinstance(patterns, list):
            raise ValueError("not a tool call")
    except Exception:  # noqa: BLE001 - whatever it is, the call does not go on
        return "muxtower: the concierge's tool guard could not check this call, so it is blocked"
    if allowed(name, [p for p in patterns if isinstance(p, str)]):
        return None
    return f"muxtower: the concierge has muxtower's tools only; {name} is not one of them"


def main(argv: list[str]) -> int:
    try:
        why = decide(argv[1], sys.stdin.buffer.read())
    except Exception:  # noqa: BLE001
        why = "muxtower: the concierge's tool guard could not check this call, so it is blocked"
    if why is None:
        return 0
    sys.stderr.write(why + "\n")
    return BLOCK


if __name__ == "__main__":
    sys.exit(main(sys.argv))
