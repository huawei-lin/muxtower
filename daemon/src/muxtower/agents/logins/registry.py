from muxtower.agents.logins import claude, codex
from muxtower.agents.logins.ports import LoginAdapter

LOGIN_ADAPTERS = {
    "claude-code": LoginAdapter(claude.check, claude.processes, claude.label, frozenset({"darwin"})),
    "codex": LoginAdapter(codex.check, codex.processes, codex.label),
}
