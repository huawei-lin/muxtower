"""The daemon parses on the oldest Python that requires-python allows, checked on whichever Python runs the suite.

A syntax newer than the floor (3.12's `def f[T]`) once shipped and failed every import on 3.11. CI's `daemon` job
runs the whole suite on the floor; this catches the syntax half of that on `make check`'s Python too.

Best-effort: ast's feature_version catches PEP 695 generics and type aliases, but not PEP 701 f-strings or newer
stdlib names; those are caught only by CI's 3.11 daemon job, so keep that job.
"""

import ast
import re
import tomllib
from pathlib import Path

DAEMON = Path(__file__).resolve().parents[1]


def _floor() -> tuple[int, int]:
    spec = tomllib.loads((DAEMON / "pyproject.toml").read_text())["project"]["requires-python"]
    found = re.search(r">=\s*3\.(\d+)", spec)
    assert found, f"requires-python names no 3.x floor: {spec!r}"
    return (3, int(found.group(1)))


def test_every_source_parses_on_the_oldest_python_allowed() -> None:
    floor = _floor()
    files = sorted(p for d in ("src", "tests") for p in (DAEMON / d).rglob("*.py"))
    assert files
    newer = []
    for path in files:
        try:
            ast.parse(path.read_text(encoding="utf-8"), str(path), feature_version=floor)
        except SyntaxError as exc:
            newer.append(f"{path.relative_to(DAEMON)}:{exc.lineno}: {exc.msg}")
    assert not newer, f"needs a Python newer than {floor[0]}.{floor[1]}:\n" + "\n".join(newer)
