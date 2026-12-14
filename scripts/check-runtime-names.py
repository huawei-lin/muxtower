#!/usr/bin/env python3
"""Behaviour that differs by runtime comes from its runtime TOML or a registry, never from comparing its name.

Fails on a comparison with a shipped runtime's name (the `name` of runtimes/defaults/*.toml, read by
runtime_names.py) in daemon/src (==, !=, is, in a literal tuple/list/set, match/case) and app/src and glasses/src
(==, ===, !=, !==, switch/case, .includes; and an object literal keyed by a runtime's name or label, as
`{ 'Claude Code': Asterisk }`, outside test data: tests, src/test, src/fixtures, src/demo), and on such a name given to a module's or class's constant
(`X = "codex"`, `const X = 'codex'`), which would hide the comparisons made through it. In daemon/src also on
the name as a call's argument (`specs.get("codex")`, `runtime="codex"`), in `Literal[...]`, as a dict
display's key (a registry keyed by runtime belongs in its TOML), and as part of a field's name in the
settings and API models (`codex_mode`).

Not checked yet (backlog): function names after a plan family (plan-usage adapters: their naming needs a
design); a runtime's label in TypeScript string literals (demo data and fixtures say it: they need an
exemption); readers that tell a file's kind by its name (`basename(…).startswith(…)`: a review item); and the
`[codex]` settings section, to become a shared-server one. Python is read with `ast`,
TypeScript with the app's own `typescript` (check-runtime-names.mjs): one parser per language, so two scripts.
A comparison that must stay is listed in runtime-names-allowed.txt with its reason, by path and line text;
an entry that no longer matches fails too. `--self-test` checks the check."""

import ast
import json
import subprocess
import sys
from pathlib import Path

from runtime_names import ROOT, shipped

DAEMON = ROOT / "daemon" / "src"
# Where a field named after a runtime (`codex_mode`) is a setting or an API field: the models people configure
# and clients read.
FIELD_FILES = ("muxtower/config.py", "muxtower/settings/", "models.py")


def fields_checked(path: str) -> bool:
    return path.endswith(FIELD_FILES[0]) or FIELD_FILES[1] in path or path.endswith(FIELD_FILES[2])


def python_findings(source: str, names: set[str], fields: bool = False) -> set[int]:
    def literal(node: ast.AST | None) -> bool:
        return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in names

    snakes = {name.replace("-", "_") for name in names}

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
        elif isinstance(node, ast.Call):  # a name passed on: specs.get("codex"), Runtime(name="codex")
            found.update(a.lineno for a in [*node.args, *(k.value for k in node.keywords)] if literal(a))
        elif isinstance(node, ast.Dict):  # a registry keyed by runtime
            found.update(k.lineno for k in node.keys if k is not None and literal(k))
        elif isinstance(node, ast.Subscript) and _named(node.value, "Literal"):
            inner = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            found.update(e.lineno for e in inner if literal(e))
        elif fields and isinstance(node, ast.ClassDef):
            for statement in node.body:
                target = statement.target if isinstance(statement, ast.AnnAssign) else None
                if isinstance(target, ast.Name) and any(_has_word(target.id, snake) for snake in snakes):
                    found.add(statement.lineno)
    return found


def _named(node: ast.AST, name: str) -> bool:
    return (isinstance(node, ast.Name) and node.id == name) or (isinstance(node, ast.Attribute) and node.attr == name)


def _has_word(identifier: str, snake: str) -> bool:
    """Whether a snake_case name holds a runtime's name as whole words (`codex_mode`, not `codexes`)."""
    words, parts = identifier.split("_"), snake.split("_")
    return any(words[i : i + len(parts)] == parts for i in range(len(words)))


def typescript_findings(names: set[str], labels: set[str], source: str | None = None) -> dict[str, list[int]]:
    result = subprocess.run(
        ["node", ROOT / "scripts" / "check-runtime-names.mjs"],
        input=json.dumps({"names": sorted(names), "labels": sorted(labels), "fixture": source}),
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
if runtime in ("other", {name!r}): pass
match runtime:
    case "other" | "another": pass
    case {name!r}: pass
specs.get({name!r})
Runtime(name={name!r})
provider: Literal["other", {name!r}]
class Settings(BaseModel):
    {name.replace("-", "_")}_mode: str
    {name.replace("-", "_")}s: str
"""
    assert python_findings(python, {name}) == {1, 2, 3, 4, 5, 7, 9, 11, 12, 14, 15, 17, 20, 23, 24, 25, 26}
    assert python_findings(python, {name}, fields=True) == python_findings(python, {name}) | {28}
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
const ICONS = {{ {name!r}: Hexagon, other: Bot }}
const LABELS = {{
  {name.replace("-", "_")}: 'x', ['{name}']: 'y', "Some Label": 'z',
}}
f({{ runtime: {name!r} }})
"""
    found = typescript_findings({name, name.replace("-", "_")}, {"Some Label"}, typescript)
    assert found == {"fixture.ts": [1, 2, 3, 4, 5, 7, 9, 10, 11, 13, 14, 15, 17, 19]}


def main() -> int:
    names, labels = shipped()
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

    findings = typescript_findings(names, labels)
    for path in sorted(DAEMON.rglob("*.py")):
        relative = path.relative_to(DAEMON).as_posix()
        lines = python_findings(path.read_text(encoding="utf-8"), names, fields_checked(relative))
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
                print(f"{path}:{number}: a runtime's name in code: put the behaviour in its runtime TOML or a registry (or allow-list it, with why)")
                failed = True
    for path, source in sorted(allowed - used):
        print(f"scripts/runtime-names-allowed.txt: no longer found, remove it: {path}: {source}")
        failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
