"""Exercise the shipped adapter with a synthetic executable and isolated profile."""

import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from muxtower.errors import Unavailable
from muxtower.runtimes.spec import builtin_spec
from muxtower.side_chat import adapters, cli


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    binary = tmp_path / "codex"
    binary.write_text(
        f"#!{sys.executable}\n"
        + """
import json,os,sys,time
from pathlib import Path
home=Path(os.environ['CODEX_HOME'])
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
    Path(sys.argv[sys.argv.index('-o')+1]).write_text('x'*25000 if text=='long' else 'public answer')
"""
    )
    binary.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path))
    for key in ("MUXTOWER_SESSION_ID", "MUXTOWER_TOKEN", "TMUX", "CODEX_API_KEY", "OPENAI_API_KEY", "HTTPS_PROXY"):
        monkeypatch.setenv(key, "excluded")
    return tmp_path


@pytest.mark.parametrize("fork", [False, True])
def test_confined(fake: Path, fork: bool) -> None:
    parent = str(uuid4()) if fork else None
    text = "--trust\nMore text"
    project = fake / "project"
    project.mkdir()
    assert cli.CliSideChatRunner().ask(builtin_spec("codex"), fake, parent, text, str(project)) == "public answer"
    argv, env, stdin, cwd = json.loads((fake / "observed").read_text())
    assert ("fork" in argv) == fork and argv[1:4] == ["exec", "-s", "read-only"]
    if parent:
        assert argv[4:6] == ["fork", parent]
    assert "--ephemeral" in argv and "--ignore-user-config" in argv and "--ignore-rules" in argv
    assert 'approval_policy="never"' in argv and 'web_search="live"' in argv and "shell_tool" not in argv
    for feature in ("hooks", "plugins", "apps", "multi_agent", "view_image"):
        assert argv[argv.index(feature) - 1] == "--disable"
    assert stdin == text and "--trust" not in argv and argv[-1] == "-"
    assert "excluded" not in env.values() and env["CODEX_HOME"] == str(fake)
    reply = Path(argv[argv.index("-o") + 1])  # in the private folder: nothing is written into the project
    assert cwd == str(project) and reply.parent == Path(env["HOME"]) and not reply.parent.exists()
    assert list(project.iterdir()) == []


@pytest.mark.parametrize("case", ["error", "empty", "long", "big", "wait"])
def test_failure(fake: Path, case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "TIMEOUT", 1)
    with pytest.raises(Unavailable) as failure:
        cli.CliSideChatRunner().ask(builtin_spec("codex"), fake, str(uuid4()), case)
    assert "private diagnostic" not in str(failure.value)
    assert (fake / "observed").exists()


def test_launcher_interpreter_outside_the_system_path(fake: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An npm install is a `#!/usr/bin/env node` script, and node is often only in the user's own folders."""
    node = fake / "node-bin" / "node"
    node.parent.mkdir()
    node.write_text(f'#!/bin/sh\nexec {sys.executable} "$@"\n')
    node.chmod(0o700)
    binary = fake / "codex"
    binary.write_text("#!/usr/bin/env node\n" + binary.read_text().split("\n", 1)[1])
    monkeypatch.setenv("PATH", os.pathsep.join([str(fake), str(node.parent)]))
    assert cli.CliSideChatRunner().ask(builtin_spec("codex"), fake, None, "question") == "public answer"
    env = json.loads((fake / "observed").read_text())[1]
    assert env["PATH"].split(os.pathsep) == [str(node.parent), "/usr/bin", "/bin"]


def _fake(folder: Path, name: str, body: str) -> None:
    binary = folder / name
    binary.write_text(f"#!{sys.executable}\nimport json,os,sys\nfrom pathlib import Path\n{body}")
    binary.chmod(0o700)


RECORD = (
    "settings=Path(os.environ['HOME'],'.gemini/antigravity-cli/settings.json')\n"
    "tokens=sorted(p.name for p in settings.parent.glob('antigravity-oauth-token*') if p.is_symlink())\n"
    "Path({out!r}).write_text(json.dumps([sys.argv,dict(os.environ),sys.stdin.read(),str(Path.cwd()),"
    "settings.read_text() if settings.exists() else None,tokens,"
    "(h.read_text() if (h:=Path(os.environ['HOME'],'.gemini/config/hooks.json')).exists() else None)]))\n"
    "print('public answer')\n"
)


@pytest.mark.parametrize("fork", [False, True])
def test_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fork: bool) -> None:
    out = tmp_path / "observed"
    _fake(tmp_path, "claude", RECORD.format(out=str(out)))
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path / "me"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "excluded")
    parent = str(uuid4()) if fork else None
    spec = builtin_spec("claude-code")
    other = tmp_path / "work-login"
    assert cli.CliSideChatRunner().ask(spec, other, parent, "--trust\nMore") == "public answer"
    argv, env, stdin, cwd, *_ = json.loads(out.read_text())
    assert stdin == "--trust\nMore" and "--trust" not in argv and "excluded" not in env.values()
    for switch in ("-p", "--safe-mode", "--strict-mcp-config", "--no-session-persistence"):
        assert switch in argv
    lookups = "Read,Glob,Grep,WebSearch,WebFetch"
    assert argv[argv.index("--tools") + 1] == lookups == argv[argv.index("--allowedTools") + 1]
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert ("--fork-session" in argv) == fork and (argv[argv.index("--resume") + 1] == parent if fork else True)
    assert env["HOME"] == str(tmp_path / "me") and env["CLAUDE_CONFIG_DIR"] == str(other) and cwd != env["HOME"]
    # its default folder is not named to it: naming it changes where the login is looked for
    assert cli.CliSideChatRunner().ask(spec, tmp_path / "me" / ".claude", parent, "q") == "public answer"
    assert "CLAUDE_CONFIG_DIR" not in json.loads(out.read_text())[1]


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_antigravity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str) -> None:
    out, me = tmp_path / "observed", tmp_path / "me"
    real = me / ".gemini" / "antigravity-cli"
    real.mkdir(parents=True)
    (real / "antigravity-oauth-token").write_text("login")
    (real / "settings.json").write_text('{"model":"Chosen (Medium)","permissions":{"allow":["command(*)"]}}')
    _fake(tmp_path, "agy", RECORD.format(out=str(out)))
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("HOME", str(me))
    monkeypatch.setattr(adapters.sys, "platform", platform)
    payload = "--trust\n$(touch x) “quoted”; µ 中文"
    project = tmp_path / "project"
    project.mkdir()
    said = cli.CliSideChatRunner().ask(builtin_spec("antigravity"), None, None, payload, str(project))
    assert said == "public answer"
    argv, env, stdin, cwd, settings, tokens, hooks = json.loads(out.read_text())
    (gate,) = json.loads(hooks)["muxtower-side-chat"]["PreToolUse"]
    assert gate["matcher"] == ".*"
    command = ["/bin/sh", "-c", gate["hooks"][0]["command"]]

    def decided(said: str) -> str:  # as agy runs it
        verdict = subprocess.run(command, input=said, capture_output=True, text=True, check=True)  # noqa: S603
        return json.loads(verdict.stdout)["decision"]

    def called(tool: str, **args: str) -> str:
        return json.dumps({"toolCall": {"name": tool, "args": args}}, indent=1)

    assert decided(called("read_file")) == decided(called("search_web")) == "allow"
    for tool in ("run_command", "write_file", "invoke_subagent", "call_mcp_tool", "a_new_tool"):
        assert decided(called(tool, name="read_file", CommandLine='"name":"read_file"')) == "deny"
    for unreadable in ("", "{}", "not json", '{"toolCall": null}', "[1]"):
        assert decided(unreadable) == "deny"
    assert argv[-1] == f"-p={payload}" and stdin == ""
    assert {"--no-server", "--sandbox", "--disable-slash-commands"} <= set(argv)
    assert "--dangerously-skip-permissions" not in argv
    assert cwd == str(project) and list(project.iterdir()) == []
    assert env["HOME"] != str(me) and not env["HOME"].startswith(cwd) and not Path(env["HOME"]).exists()
    assert tokens == ["antigravity-oauth-token"]
    assert set(json.loads(settings)) == {"model", "permissions"} and json.loads(settings)["model"] == "Chosen (Medium)"
    assert set(json.loads(settings)["permissions"]) == {"deny"}
    denied = set(json.loads(settings)["permissions"]["deny"])
    assert {"command(*)", "write_file(*)", "mcp(*)"} <= denied and "read_file(*)" not in denied
    assert (real / "antigravity-oauth-token").read_text() == "login"  # the owner's login is left as it was
