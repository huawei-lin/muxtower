#!/usr/bin/env python3
"""Behaviour that differs by runtime comes from its runtime TOML or a registry, never from comparing its name.

Fails on a comparison with a shipped runtime's name (the `name` of runtimes/defaults/*.toml) in daemon/src
(==, !=, is, in a literal tuple/list/set, match/case) and app/src and glasses/src (==, ===, !=, !==,
switch/case, .includes), and on such a name given to a module's or class's constant (`X = "codex"`,
`const X = 'codex'`), which would hide the comparisons made through it. Python is read with `ast`,
TypeScript with the app's own `typescript` (check-runtime-names.mjs): one parser per language, so two scripts.
A comparison that must stay is listed in runtime-names-allowed.txt with its reason, by path and line text;
an entry that no longer matches fails too. `--self-test` checks the check."""

import ast
import json
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DAEMON = ROOT / "daemon" / "src"
DEFAULTS = DAEMON / "muxtower" / "runtimes" / "defaults"


def python_findings(source: str, names: set[str]) -> set[int]:
    def literal(node: ast.AST) -> bool:
        return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in names

    found = set()
    module = ast.parse(source)
    # A name held in a module's or class's own constant: every comparison through it is the constant's.
    for scope in [module, *(node for node in ast.walk(module) if isinstance(node, ast.ClassDef))]:
        for statement in scope.body:
            if isinstance(statement, (ast.Assign, ast.AnnAssign)) and statement.value and literal(statement.value):
                found.add(statement.lineno)
    for node in ast.walk(module):
        if isinstance(node, ast.Compare):
            for left, op, right in zip([node.left, *node.comparators], node.ops, node.comparators):
                candidates = [left, right]
                if isinstance(op, (ast.In, ast.NotIn)) and isinstance(right, (ast.Tuple, ast.List, ast.Set)):
                    candidates.extend(right.elts)
                if isinstance(op, (ast.Eq, ast.NotEq, ast.Is, ast.IsNot, ast.In, ast.NotIn)):
                    found.update(value.lineno for value in candidates if literal(value))
        elif isinstance(node, ast.MatchValue) and literal(node.value):
            found.add(node.value.lineno)
    return found


def typescript_findings(names: set[str], source: str | None = None) -> dict[str, list[int]]:
    result = subprocess.run(
        ["node", ROOT / "scripts" / "check-runtime-names.mjs"],
        input=json.dumps({"names": sorted(names), "fixture": source}),
        text=True,
        stdout=subprocess.PIPE,
        check=True,
    )
    return json.loads(result.stdout)


def self_test(name: str) -> None:
    python = f"""if runtime == {name!r}: pass
if {name!r} != runtime: pass
if runtime is {name!r}: pass
if runtime is not {name!r}: pass
if runtime in ({name!r},): pass
if runtime not in [
    {name!r},
]: pass
if runtime in {{{name!r}}}: pass
match runtime:
    case "other" | {name!r}: pass
registry = {{{name!r}: adapter}}
# runtime == {name!r}
RUNTIME = {name!r}
KIND: str = {name!r}
class Spec:
    runtime = {name!r}
    def f(self):
        local = {name!r}
"""
    assert python_findings(python, {name}) == {1, 2, 3, 4, 5, 7, 9, 11, 14, 15, 17}
    typescript = f"""runtime === {name!r}
{name!r} !== runtime
runtime == `{name}`
runtime != {name!r}
switch (runtime) {{ case {name!r}: break }}
([
    {name!r}
] as const).includes(runtime)
ids.includes({name!r});
[{name!r}]['includes'](runtime)
const registry = {{ [{name!r}]: adapter }}
// runtime === {name!r}
const RUNTIME = {name!r}
export const KIND = {name!r} as const
class Spec {{ runtime = {name!r} }}
function f() {{ const local = {name!r} }}
"""
    assert typescript_findings({name}, typescript) == {"fixture.ts": [1, 2, 3, 4, 5, 7, 9, 10, 13, 14, 15]}


def main() -> int:
    names = {tomllib.loads(path.read_text(encoding="utf-8"))["name"] for path in DEFAULTS.glob("*.toml")}
    if sys.argv[1:] == ["--self-test"]:
        self_test(min(names))
        return 0

    allowed = set()
    for line in (ROOT / "scripts" / "runtime-names-allowed.txt").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            path, source, reason = line.split("\t")
            if not reason.strip():
                raise ValueError(f"missing reason for {path}: {source}")
            allowed.add((path, source))

    findings = typescript_findings(names)
    for path in sorted(DAEMON.rglob("*.py")):
        lines = python_findings(path.read_text(encoding="utf-8"), names)
        if lines:
            findings[path.relative_to(ROOT).as_posix()] = sorted(lines)
    failed = False
    used = set()
    for path, numbers in sorted(findings.items()):
        lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
        for number in numbers:
            key = (path, lines[number - 1].strip())
            if key in allowed:
                used.add(key)
            else:
                print(f"{path}:{number}: a runtime's name compared: put the behaviour in its runtime TOML or a registry")
                failed = True
    for path, source in sorted(allowed - used):
        print(f"scripts/runtime-names-allowed.txt: no longer found, remove it: {path}: {source}")
        failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
