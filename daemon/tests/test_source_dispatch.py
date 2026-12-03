"""What a source may do is a Protocol it implements, checked with isinstance (AGENTS.md › Forbidden)."""

import re
from pathlib import Path

import muxtower

PROBE = re.compile(r"\bhasattr\(source\b")


def test_no_source_is_asked_for_a_method_by_name() -> None:
    root = Path(muxtower.__file__).parent
    found = [
        f"{path.relative_to(root)}:{n}"
        for path in root.rglob("*.py")
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if PROBE.search(line)
    ]
    assert found == [], "give the source a Protocol (sessions/ports.py) and check it with isinstance"
