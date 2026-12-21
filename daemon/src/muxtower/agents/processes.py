"""Every agent plugin's answer for a pane, asked in turn: the first that recognizes the pane's agent
answers (a pane runs one agent; each plugin finds only its own)."""

from muxtower.sessions.claude_processes import ClaudeProcess
from muxtower.sessions.naming import AgentName
from muxtower.sessions.ports import (
    ClaudeProcessPort,
    ConversationLookup,
    GoalLookup,
    PaneAgentLookup,
    PaneThreads,
    ScopedProcesses,
    TranscriptLookup,
)


class AgentProcesses:
    def __init__(self, plugins: list[ClaudeProcessPort]) -> None:
        self.scoped = {p.runtime: p for p in plugins if isinstance(p, ScopedProcesses)}
        self.plugins = [p for p in plugins if not isinstance(p, ScopedProcesses)]

    def remote_id(self, pane_pid: int, screen: str = "") -> str | None:
        return next((found for p in self.plugins if (found := p.remote_id(pane_pid, screen))), None)

    def transcript(self, pane_pid: int, screen: str = "") -> str | None:
        return next((found for p in self.plugins if (found := p.transcript(pane_pid, screen))), None)

    def name(self, pane_pid: int, screen: str = "") -> str | None:
        return next((found for p in self.plugins if (found := p.name(pane_pid, screen))), None)

    def main_hint(self, home: str, path: str) -> str | None:
        return next((p.main_hint(home, path) for p in self.plugins if isinstance(p, PaneThreads)), None)

    def open_threads(self, pane_pid: int) -> tuple[tuple[str, ...], bool]:
        for reader in self.plugins:
            if isinstance(reader, PaneThreads):
                paths, attached = reader.open_threads(pane_pid)
                if paths or attached:
                    return paths, attached
        return (), False

    def only_root(self, pane_pid: int, thread: str) -> bool | None:
        readers = (p for p in self.plugins if isinstance(p, PaneThreads))
        return next((found for p in readers if (found := p.only_root(pane_pid, thread)) is not None), None)

    def _panes(self) -> list[PaneAgentLookup]:
        return [p for p in self.plugins if isinstance(p, PaneAgentLookup)]

    def _conversations(self) -> list[ConversationLookup]:
        return [p for p in self.plugins if isinstance(p, ConversationLookup)]

    def name_origin(self, pane_pid: int, screen: str = "") -> AgentName | None:
        return next((found for p in self._panes() if (found := p.name_origin(pane_pid, screen))), None)

    def moved(self, pane_pid: int, screen: str = "") -> bool:
        return any(p.moved(pane_pid, screen) for p in self._panes())

    def former_remote_ids(self, pane_pid: int) -> list[str]:
        return [remote_id for p in self._panes() for remote_id in p.former_remote_ids(pane_pid)]

    def stamp(self) -> object:
        return tuple(p.stamp() for p in self._conversations())

    def goal_for(self, transcript: str) -> str | None:
        for plugin in self.plugins:
            if isinstance(plugin, GoalLookup) and (goal := plugin.goal_for(transcript)):
                return goal
        return None

    def transcript_for(self, agent_id: str) -> str | None:
        return next(
            (found for p in self.plugins if isinstance(p, TranscriptLookup) and (found := p.transcript_for(agent_id))),
            None,
        )

    def agent_for_remote(self, remote_id: str) -> str | None:
        return next((found for p in self._conversations() if (found := p.agent_for_remote(remote_id))), None)

    def conversation_of(self, remote_id: str) -> tuple[str, str] | None:
        return next((found for p in self._conversations() if (found := p.conversation_of(remote_id))), None)

    def holder(self, agent_id: str) -> str | None:
        return next((found for p in self._conversations() if (found := p.holder(agent_id)) is not None), None)

    def ended_bridges(self) -> dict[str, str]:
        return {k: v for p in self._conversations() for k, v in p.ended_bridges().items()}

    def carries(self, transcript: str, first: str) -> bool:
        return any(p.carries(transcript, first) for p in self._conversations())

    def running(self) -> dict[str, ClaudeProcess]:
        return {k: v for p in self.plugins for k, v in p.running().items()}
