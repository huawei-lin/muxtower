"""Changing top-level keys of the config file, as the `muxtower` command does (`expose`), in one atomic write.

A running daemon reads the file again while the command writes it (LAN mode, `lan/config.py`), so every change
of one command lands at once: the new text goes to a file beside the target, then replaces it (os.replace), with
the target's own mode. A symlinked config (dotfiles) is followed: the file it points to is replaced, the link
kept. The file's comments and other keys stay as they were; a key the command cannot set safely (a multi-line
value) leaves the file alone."""

import json
import os
import stat
import sys
import tempfile
import tomllib
from pathlib import Path

Value = str | list[str] | None


def with_key(text: str, key: str, value: Value) -> str:
    """The config file's text with its top-level `key` set to `value` (None: removed)."""
    lines = text.splitlines()
    top = next((i for i, line in enumerate(lines) if line.lstrip().startswith("[")), len(lines))
    found = next((i for i in range(top) if lines[i].partition("=")[0].strip() == key), None)
    entry = [] if value is None else [f"{key} = {json.dumps(value)}"]
    if found is not None:
        # Preserve a trailing comment even when removing the key.
        for index, char in enumerate(lines[found]):
            if char == "#":
                try:
                    tomllib.loads(lines[found][:index])
                except tomllib.TOMLDecodeError:
                    continue
                entry.append(lines[found][index:])
                break
        lines[found : found + 1] = entry
        # A removed key takes with it the blank line that set it apart, so removing what was added restores it.
        blank_after = found < len(lines) and not lines[found].strip()
        if not entry and blank_after and (found == 0 or not lines[found - 1].strip()):
            del lines[found]
    else:
        lines[0:0] = entry + ([""] if entry and lines else [])
    result = "\n".join(lines) + "\n" if lines else ""
    try:
        expected = tomllib.loads(text)
        if value is None:
            expected.pop(key, None)
        else:
            expected[key] = value
        done = tomllib.loads(result) == expected
    except tomllib.TOMLDecodeError:
        done = False
    if not done:  # a multi-line value, say: leave the file alone
        raise ValueError(f"cannot set {key} in the config file; set it by hand")
    return result


def with_keys(text: str, changes: dict[str, Value]) -> str:
    for key, value in changes.items():
        text = with_key(text, key, value)
    return text


def write_keys(file: Path, changes: dict[str, Value]) -> bool:
    """Sets every key of `changes` in one write; False (said on stderr) when it cannot."""
    target = Path(os.path.realpath(file))
    try:
        text = target.read_text() if target.exists() else ""
        result = with_keys(text, changes)
    except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
        print(f"{file}: {exc}", file=sys.stderr)
        return False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        mode = stat.S_IMODE(target.stat().st_mode) if target.exists() else 0o600
        with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False, prefix=f".{target.name}.") as handle:
            handle.write(result)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.chmod(handle.name, mode)
            os.replace(handle.name, target)
        except OSError:
            os.unlink(handle.name)
            raise
    except OSError as exc:
        print(f"{file}: cannot write it: {exc.strerror or exc}", file=sys.stderr)
        return False
    return True
