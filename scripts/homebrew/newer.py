#!/usr/bin/env python3
"""Should the tap get this release? Never a downgrade, never an empty commit (docs/release.md › Homebrew).

  newer.py FORMULA VERSION    prints `go` when VERSION is newer than the formula's (or there is no formula yet),
                              else why not; exits 0 either way, and sets `go=true|false` in $GITHUB_OUTPUT
  newer.py --self-test

Versions compare as PEP 440 (packaging.version), never as strings: 0.1.40 is older than 0.1.338."""

import os
import re
import sys
from pathlib import Path

try:
    from packaging.version import InvalidVersion, Version
except ImportError:  # the release jobs: pip's own copy, so nothing is downloaded where the tap's key is
    from pip._vendor.packaging.version import InvalidVersion, Version  # type: ignore[no-redef]

URL = re.compile(r'^  url "[^"]*/muxtower-([^"/]+)\.tar\.gz"$', re.MULTILINE)


def decide(formula: str | None, version: str) -> tuple[bool, str]:
    new = Version(version)
    if formula is None:
        return True, f"go: the tap has no formula yet; {new}"
    found = URL.findall(formula)
    if len(found) != 1:
        raise ValueError("the tap's formula names no single muxtower sdist")
    try:
        old = Version(found[0])
    except InvalidVersion as exc:
        raise ValueError(f"the tap's formula has an unreadable version: {exc}") from exc
    if new > old:
        return True, f"go: {old} -> {new}"
    if new == old:
        return False, f"stop: the tap already has {new}"
    return False, f"stop: the tap has {old}, newer than {new}"


def self_test() -> None:
    def formula(v: str) -> str:
        return f'class Muxtower < Formula\n  url "https://files.pythonhosted.org/packages/a/b/muxtower-{v}.tar.gz"\n'

    assert decide(None, "0.1.338")[0]
    assert decide(formula("0.1.337"), "0.1.338")[0]
    assert decide(formula("0.1.40"), "0.1.338")[0], "numbers, not strings"
    assert not decide(formula("0.1.338"), "0.1.338")[0], "equal: no empty commit"
    assert not decide(formula("0.1.339"), "0.1.338")[0], "never a downgrade"
    assert not decide(formula("0.2.0"), "0.1.338")[0]
    for broken in ("class Muxtower < Formula\n", formula("0.1.1") + formula("0.1.2"), formula("not.a.version!")):
        try:
            decide(broken, "0.1.338")
        except ValueError:
            continue
        raise AssertionError(broken)
    print("newer.py: self-test passed")


def main(argv: list[str]) -> int:
    if argv == ["--self-test"]:
        self_test()
        return 0
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    path = Path(argv[0])
    try:
        go, why = decide(path.read_text() if path.exists() else None, argv[1])
    except (ValueError, InvalidVersion) as exc:
        print(f"newer.py: {exc}", file=sys.stderr)
        return 1
    print(why)
    if out := os.environ.get("GITHUB_OUTPUT"):
        with open(out, "a") as f:
            f.write(f"go={'true' if go else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
