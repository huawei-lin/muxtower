"""Which class implements which optional Protocol of `ports.py`, for mypy alone (nothing imports this): isinstance
compares method names only, mypy their signatures too. A class that implements one is added here."""

from muxtower.agents.agy_processes import AgyProcesses
from muxtower.agents.codex.processes import CodexProcesses
from muxtower.agents.processes import AgentProcesses
from muxtower.nodes.source import NodeSource
from muxtower.sessions import ports
from muxtower.sessions.claude_processes import ClaudeProcesses
from muxtower.sources.codex.service import CodexSource
from muxtower.sources.remote_control.service import RemoteControlSource

SCOPED: tuple[type[ports.ScopedProcesses], ...] = (AgyProcesses,)
PANE_THREADS: tuple[type[ports.PaneThreads], ...] = (CodexProcesses, AgentProcesses)
PANE_AGENTS: tuple[type[ports.PaneAgentLookup], ...] = (ClaudeProcesses, AgentProcesses)
CONVERSATIONS: tuple[type[ports.ConversationLookup], ...] = (ClaudeProcesses, AgentProcesses)
PANE_INPUT: tuple[type[ports.PaneInputSource], ...] = (NodeSource,)
INLINE_MEDIA: tuple[type[ports.InlineMediaSource], ...] = (RemoteControlSource,)
RETITLING: tuple[type[ports.RetitlingSource], ...] = (RemoteControlSource,)
ERROR_READING: tuple[type[ports.ErrorReadingSource], ...] = (RemoteControlSource, CodexSource)
TURN_ENDS: tuple[type[ports.TurnEndSource], ...] = (RemoteControlSource,)
