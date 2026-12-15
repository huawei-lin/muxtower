#!/usr/bin/env python3
"""Every prompt the daemon types into a session, or starts one with, says whose words it is: everything the owner
did not write opens with muxtower's own head (`teams/heads.py`), and the conversation folds it as team traffic.

Finds each call in daemon/src that hands an agent text (`SendInput(text=…)` or `SendInput.model_construct(text=…)`) or a first prompt (a `prompt=`
keyword) and fails unless its file and enclosing function are in daemon-writes-allowed.txt, either with the head
function it goes through (`head: <name>`, which must appear in that file) or with why it has none (`none: <why>`:
the owner's route, a slash command, a node forwarding what its hub wrote). An entry that no longer matches fails
too. `--self-test` checks the check."""

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DAEMON = ROOT / "daemon" / "src"
ALLOWED = ROOT / "scripts" / "daemon-writes-allowed.txt"
SKIP = ("muxtower/vendor/",)


def _name(f: ast.expr) -> str:
    return f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""


def findings(source: str) -> list[tuple[int, str]]:
    """Each write: its line and the function it is in (`Class.method`, or `<module>`)."""
    found: list[tuple[int, str]] = []

    def visit(node: ast.AST, scope: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            inner = scope
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                inner = [*scope, child.name]
            if isinstance(child, ast.Call):
                words = {k.arg for k in child.keywords}
                callee = child.func
                if isinstance(callee, ast.Attribute) and callee.attr == "model_construct":
                    callee = callee.value
                if (_name(callee) == "SendInput" and "text" in words) or "prompt" in words:
                    found.append((child.lineno, ".".join(scope) or "<module>"))
            visit(child, inner)

    visit(ast.parse(source), [])
    return found


def names_in(source: str) -> set[str]:
    module = ast.parse(source)
    out: set[str] = set()
    for node in ast.walk(module):
        if isinstance(node, ast.Name):
            out.add(node.id)
        elif isinstance(node, ast.Attribute):
            out.add(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.add(node.name)
        elif isinstance(node, ast.ImportFrom):
            out.update(a.asname or a.name for a in node.names)
    return out


def self_test() -> None:
    source = """from x import SendInput, CreateSession
def tell(d):
    d.send_input("s", SendInput(text="hi", enter=True))
    d.send_input("s", SendInput(key="Enter"))
class Starter:
    def start(self):
        return CreateSession(cwd="/", prompt=self.words)
    def fit(self):
        return Fit(words_in_prompt=3)
SendInput(text="top")
SendInput.model_construct(text="handover", enter=True)
"""
    assert findings(source) == [(3, "tell"), (7, "Starter.start"), (10, "<module>"), (11, "<module>")], findings(source)
    assert {"tell", "SendInput", "words"} <= names_in(source)


def main() -> int:
    if sys.argv[1:] == ["--self-test"]:
        self_test()
        return 0
    allowed: dict[tuple[str, str], str] = {}
    for line in ALLOWED.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            path, function, why = line.split("\t")
            if not (why.startswith("head: ") or why.startswith("none: ")) or not why.split(": ", 1)[1].strip():
                raise ValueError(f"{path} {function}: say `head: <function>` or `none: <why>`")
            allowed[(path, function)] = why
    failed = False
    used = set()
    for path in sorted(DAEMON.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if any(s in rel for s in SKIP):
            continue
        source = path.read_text(encoding="utf-8")
        for number, function in findings(source):
            why = allowed.get((rel, function))
            if why is None:
                print(f"{rel}:{number}: text typed into a session or a first prompt, in {function}: head it through "
                      "teams/heads.py, or list it in scripts/daemon-writes-allowed.txt with why it has no head")  # fmt: skip
                failed = True
                continue
            used.add((rel, function))
            if why.startswith("head: ") and why.removeprefix("head: ").split()[0] not in names_in(source):
                print(f"{rel}:{number}: {function} names {why!r}, which this file does not use")
                failed = True
    for rel, function in sorted(set(allowed) - used):
        print(f"scripts/daemon-writes-allowed.txt: no longer found, remove it: {rel} {function}")
        failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
