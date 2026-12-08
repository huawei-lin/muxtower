from muxtower.agents.logins import claude, codex
from muxtower.agents.logins.ports import LoginAdapter

LOGIN_ADAPTERS = {
    "claude-code": LoginAdapter(
        claude.check,
        claude.processes,
        claude.label,
        frozenset({"darwin"}),
        own_label=lambda accounts: accounts.claude(),
    ),
    "codex": LoginAdapter(codex.check, codex.processes, codex.label, own_label=lambda accounts: accounts.codex()),
}
