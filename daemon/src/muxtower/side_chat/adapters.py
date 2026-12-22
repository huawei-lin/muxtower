"""Shipped side question adapters: how each agent's CLI is asked on the side, confined to looking things up where the
CLI can hold it to that. A CLI release that does not know one of the confining switches refuses to run."""

import json
import shlex
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from muxtower.agents.agy_files import default_home as agy_folder
from muxtower.agents.home import runtime_home
from muxtower.runtimes.spec import RuntimeConfig

DISABLED = (
    "hooks",
    "apps",
    "plugins",
    "shell_snapshot",
    "skill_mcp_dependency_install",
    "view_image",
    "goals",
    "image_generation",
    "computer_use",
    "browser_use",
    "multi_agent",
)
# Claude Code's tools a side question may use: reading the project and the web, nothing that changes anything.
LOOKUPS = "Read,Glob,Grep,WebSearch,WebFetch"
# Antigravity has no switch that takes its tools away. Its permission rules refuse them ahead of every other rule,
# and a PreToolUse hook refuses every call, web search and the others no rule names included.
DENIED = (
    "command(*)",
    "write_file(*)",
    "read_url(*)",
    "execute_url(*)",
    "download_url(*)",
    "mcp(*)",
)
# agy's tools a side question may use, as its print mode names them. Every other call is refused, those the rules
# above do not cover (a subagent) included.
AGY_LOOKUPS = ("read_file", "search_web")
REFUSAL = {"decision": "deny", "reason": "Side chat only reads files and searches the web."}
# Refuses what it cannot read: a hook that fails lets the call through.
GATE = (
    "import json,sys\n"
    "try: name=json.load(sys.stdin)['toolCall']['name']\n"
    "except Exception: name=None\n"
    f"print(json.dumps({{'decision':'allow'}} if name in {AGY_LOOKUPS!r} else {REFUSAL!r}))"
)
REFUSE = {
    "PreToolUse": [
        {
            "matcher": ".*",
            "hooks": [
                {
                    "type": "command",
                    "command": f"{shlex.quote(sys.executable)} -I -c {shlex.quote(GATE)}",
                    "timeout": 10,
                },
            ],
        }
    ]
}


@dataclass(frozen=True)
class Login:
    """What a child's environment is made from: its private folder, the session's login folder (None: the adapter
    needs none), the shipped spec, and the daemon's user's home."""

    private: Path
    home: Path | None
    spec: RuntimeConfig
    user: Path


@dataclass(frozen=True)
class SideAdapter:
    arguments: Callable[[str | None, str, str], list[str]]  # (the thread to fork, the payload, the reply's file)
    environment: Callable[[Login], dict[str, str]]  # its HOME and login; may write into the private folder
    forks: bool = True  # False: it cannot copy a thread, so it is given the recent conversation instead
    reply: str | None = None  # the file its answer is written to; None: its output
    stdin: bool = True  # False: the payload is among its arguments
    launcher_needs: tuple[str, ...] = ()  # programs an install of the CLI may be a script for


def _codex_exec(parent: str | None, payload: str, reply: str) -> list[str]:
    args = ["exec", "-s", "read-only"]  # its shell reads files; the sandbox refuses writes and the network
    if parent:
        args.extend(["fork", parent])
    args.extend(
        [
            "--ephemeral",
            "--skip-git-repo-check",
            "--ignore-user-config",
            "--ignore-rules",
            "-c",
            'approval_policy="never"',
            "-c",
            'web_search="live"',
        ]
    )
    for feature in DISABLED:
        args.extend(["--disable", feature])
    return [*args, "-o", reply, "-"]


def _codex_environment(login: Login) -> dict[str, str]:
    assert login.spec.account_home_env and login.home
    return {"HOME": str(login.private), login.spec.account_home_env: str(login.home)}


def _claude_print(parent: str | None, payload: str, reply: str) -> list[str]:
    args = [
        "-p",
        "--safe-mode",  # no CLAUDE.md, hooks, plugins, skills or MCP servers
        "--strict-mcp-config",
        "--setting-sources",
        "",
        "--tools",
        LOOKUPS,
        "--allowedTools",
        LOOKUPS,
        "--no-session-persistence",
        "--disable-slash-commands",
    ]
    return [*args, "--resume", parent, "--fork-session"] if parent else args


def _claude_environment(login: Login) -> dict[str, str]:
    """The user's own HOME: macOS finds the Keychain login through it. The home variable is set only for a login in
    another folder, since setting it, even to the default, changes where the login is looked for."""
    assert login.spec.account_home_env and login.home
    env = {"HOME": str(login.user)}
    if login.home != runtime_home(login.spec, login.user, {}):
        env[login.spec.account_home_env] = str(login.home)
    return env


def _antigravity_print(parent: str | None, payload: str, reply: str) -> list[str]:
    return ["--no-server", "--sandbox", "--disable-slash-commands", "--print-timeout", "110s", f"-p={payload}"]


def _chosen_model(settings: Path) -> dict[str, str]:
    """The one setting of the owner's that goes along: the model their own questions would be answered by."""
    try:
        model = json.loads(settings.read_text()).get("model")
    except (OSError, ValueError, AttributeError):
        return {}
    return {"model": model} if isinstance(model, str) else {}


def _antigravity_environment(login: Login) -> dict[str, str]:
    """A private HOME holding only the login, the chosen model and what confines it: none of the owner's allow rules,
    MCP servers or hooks, and the conversation this starts goes with the folder."""
    real = agy_folder()
    home = login.private / "home"
    folder = home / real.relative_to(login.user)
    folder.mkdir(parents=True)
    for token in real.glob("antigravity-oauth-token*"):
        (folder / token.name).symlink_to(token)
    if sys.platform == "darwin":  # the login may be in the Keychain, found through HOME
        (home / "Library").mkdir()
        (home / "Library" / "Keychains").symlink_to(login.user / "Library" / "Keychains")
    settings = {**_chosen_model(real / "settings.json"), "permissions": {"deny": list(DENIED)}}
    (folder / "settings.json").write_text(json.dumps(settings))
    (home / ".gemini" / "config").mkdir()
    (home / ".gemini" / "config" / "hooks.json").write_text(json.dumps({"muxtower-side-chat": REFUSE}))
    return {"HOME": str(home)}


ADAPTERS = {
    "codex-exec": SideAdapter(_codex_exec, _codex_environment, reply="reply.txt", launcher_needs=("node",)),
    "claude-print": SideAdapter(_claude_print, _claude_environment, launcher_needs=("node",)),
    "antigravity-print": SideAdapter(_antigravity_print, _antigravity_environment, forks=False, stdin=False),
}
