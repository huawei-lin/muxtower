#!/usr/bin/env python3
"""Keep default CLI home construction out of daemon readers."""

import ast
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "daemon" / "src" / "muxtower"
RESOLVERS = {"agents/home.py", "agents/logins/registry.py", "vendor/claude_rc/credentials.py"}
failed = False
for path in SOURCE.rglob("*.py"):
    relative = path.relative_to(SOURCE).as_posix()
    if relative in RESOLVERS:
        continue
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in {".claude", ".codex"}:
            print(f"{relative}:{node.lineno}: resolve the CLI home through agents/home.py")
            failed = True
raise SystemExit(int(failed))
