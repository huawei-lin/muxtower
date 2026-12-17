"""Process plugins: what links a pane to its agent's own files (its session, transcript, name, Remote
Control id), one per runtime whose TOML declares `processes`, an adapter key here; keyed by adapter, not by
runtime. Each is made from the declaring runtime's spec: its home (`agents/home.py` agent_home) and binary."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from muxtower.agents.agy_files import default_home
from muxtower.agents.home import agent_home
from muxtower.sessions.ports import ClaudeProcessPort

if TYPE_CHECKING:
    from muxtower.runtimes.spec import RuntimeConfig


@dataclass(frozen=True)
class PluginContext:
    home: Path  # the runtime's home, where its files are
    binary: str  # the runtime's executable, as a process's argv names it
    shared_server: bool  # its shared app-server's threads can be driven from here (a source for them runs)
    proc: Path = Path("/proc")
    runtime: str = ""


def _claude(context: PluginContext) -> ClaudeProcessPort:
    # context.binary is not needed: ClaudeProcesses knows Claude Code's processes by the files they write
    # (`sessions/<pid>.json` in its home), not by their argv.
    from muxtower.sessions.claude_processes import ClaudeProcesses

    return ClaudeProcesses(context.home, context.proc)


def _codex(context: PluginContext) -> ClaudeProcessPort:
    from muxtower.agents.codex.processes import CodexProcesses

    return CodexProcesses(context.home, context.proc, shared=context.shared_server, binary=context.binary)


def _agy(context: PluginContext) -> ClaudeProcessPort:
    from muxtower.agents.agy_processes import AgyProcesses

    return AgyProcesses(context.home, context.proc, context.binary, context.runtime)


PROCESS_PLUGINS: dict[str, Callable[[PluginContext], ClaudeProcessPort]] = {"claude": _claude, "codex": _codex}

PROCESS_PLUGINS["agy"] = _agy
DEFAULT_HOMES = {"agy": default_home}


def process_plugins(
    runtimes: "Mapping[str, RuntimeConfig]", shared_server: Callable[[str], bool]
) -> list[ClaudeProcessPort]:
    """One plugin per runtime that declares one (a runtime with no home has no files to read).
    `shared_server(runtime)`: a source for that runtime's shared app-server runs here."""
    plugins = []
    for spec in runtimes.values():
        home = agent_home(spec) if spec.processes else None
        if home is None and (fallback := DEFAULT_HOMES.get(spec.processes or "")):
            home = fallback()
        if spec.processes is not None and home is not None:
            plugins.append(
                PROCESS_PLUGINS[spec.processes](
                    PluginContext(home, spec.binary, shared_server(spec.name), runtime=spec.name)
                )
            )
    return plugins
