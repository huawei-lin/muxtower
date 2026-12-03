"""What a source, a port or an agent plugin may do is a Protocol it implements, checked with isinstance
(AGENTS.md › Forbidden)."""

import re
from pathlib import Path

import muxtower

# The names such objects go by here, alone or as an attribute (`self.processes`, `directory.processes`).
PROBE = re.compile(r"\b(?:has|get)attr\(\s*(?:\w+\.)*(?:source|remote|home|port|processes|plugin|lookup|p)\s*,")


def test_none_is_asked_for_a_method_by_name() -> None:
    root = Path(muxtower.__file__).parent
    found = []
    for path in root.rglob("*.py"):
        if "vendor" not in path.parts:
            text = path.read_text()
            found += [f"{path.relative_to(root)}:{text.count(chr(10), 0, m.start()) + 1}" for m in PROBE.finditer(text)]
    assert found == [], "give it a Protocol (its ports.py) and check it with isinstance"
