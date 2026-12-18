"""Exercise the shipped adapter with a synthetic executable and isolated profile."""

import json
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from muxtower.errors import Unavailable
from muxtower.runtimes.spec import builtin_spec
from muxtower.side_chat import cli


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    binary = tmp_path / "codex"
    binary.write_text(
        f"#!{sys.executable}\n"
        + """
import json,os,sys,time
from pathlib import Path
home=Path(os.environ['CODEX_HOME'])
if sys.argv[1:] == ['--version']:
    print((home/'version').read_text())
    raise SystemExit()
text=sys.stdin.read()
(home/'observed').write_text(json.dumps([sys.argv,dict(os.environ),text,str(Path.cwd())]))
if text=='big':
    print('x'*3000000)
if text=='wait':
    time.sleep(60)
if text=='error':
    print('private diagnostic',file=sys.stderr)
    raise SystemExit(1)
if text!='empty':
    Path('reply.txt').write_text('x'*25000 if text=='long' else 'public answer')
"""
    )
    binary.chmod(0o700)
    (tmp_path / "version").write_text("codex-cli 0.177.3")
    monkeypatch.setenv("PATH", str(tmp_path))
    for key in ("MUXTOWER_SESSION_ID", "MUXTOWER_TOKEN", "TMUX", "CODEX_API_KEY", "OPENAI_API_KEY", "HTTPS_PROXY"):
        monkeypatch.setenv(key, "excluded")
    return tmp_path


@pytest.mark.parametrize("fork", [False, True])
def test_confined(fake: Path, fork: bool) -> None:
    parent = str(uuid4()) if fork else None
    text = "--trust\nMore text"
    assert cli.CliSideChatRunner().ask(builtin_spec("codex"), fake, parent, text) == "public answer"
    argv, env, stdin, cwd = json.loads((fake / "observed").read_text())
    assert ("fork" in argv) == fork and argv[1:4] == ["exec", "-s", "read-only"]
    if parent:
        assert argv[4:6] == ["fork", parent]
    assert "--ephemeral" in argv and "--ignore-user-config" in argv and "--ignore-rules" in argv
    assert 'approval_policy="never"' in argv and 'web_search="disabled"' in argv
    for feature in ("shell_tool", "hooks", "plugins", "apps", "multi_agent", "view_image"):
        assert argv[argv.index(feature) - 1] == "--disable"
    assert stdin == text and "--trust" not in argv and argv[-1] == "-"
    assert "excluded" not in env.values() and env["CODEX_HOME"] == str(fake)
    assert cwd == env["HOME"] and not Path(cwd).exists()


@pytest.mark.parametrize("case", ["version", "error", "empty", "long", "big", "wait"])
def test_failure(fake: Path, case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    if case == "version":
        (fake / "version").write_text("unverified")
    monkeypatch.setattr(cli, "TIMEOUT", 1)
    with pytest.raises(Unavailable) as failure:
        cli.CliSideChatRunner().ask(builtin_spec("codex"), fake, str(uuid4()), case)
    assert "private diagnostic" not in str(failure.value)
    assert (fake / "observed").exists() == (case != "version")
