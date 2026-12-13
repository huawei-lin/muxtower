"""The shipped runtimes' names and labels, read once from runtimes/defaults/*.toml: what
check-runtime-names.py and its TypeScript half (check-runtime-names.mjs) look for."""

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / "daemon" / "src" / "muxtower" / "runtimes" / "defaults"


def shipped() -> tuple[set[str], set[str]]:
    """(names, labels) of the shipped runtimes; a runtime without a label is said by its name."""
    names, labels = set(), set()
    for path in sorted(DEFAULTS.glob("*.toml")):
        spec = tomllib.loads(path.read_text(encoding="utf-8"))
        names.add(spec["name"])
        labels.add(spec.get("label") or spec["name"])
    return names, labels
