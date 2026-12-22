from muxtower.agents.logins import claude, codex
from muxtower.agents.logins.ports import LoginAdapter

LOGIN_ADAPTERS = {
    "claude-code": LoginAdapter(
        claude.check,
        claude.processes,
        claude.label,
        frozenset({"darwin"}),
        label_root=claude.label_root,
        file=".credentials.json",
        api_key_vars=("ANTHROPIC_API_KEY",),
    ),
    "codex": LoginAdapter(codex.check, codex.processes, codex.label, file="auth.json"),
}
