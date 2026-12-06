from muxtower.agents.logins import claude, codex
from muxtower.agents.logins.ports import LoginAdapter

LOGIN_ADAPTERS = {
    "claude-code": LoginAdapter(
        claude.check,
        ".claude",
        frozenset({"darwin"}),
        (
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_AUTH_TOKEN",
            "CLAUDE_CODE_OAUTH_TOKEN",
            "CLAUDE_CODE_USE_BEDROCK",
            "CLAUDE_CODE_USE_VERTEX",
            "CLAUDE_CODE_USE_FOUNDRY",
        ),
    ),
    "codex": LoginAdapter(codex.check, ".codex", auth_overrides=("OPENAI_API_KEY", "CODEX_API_KEY")),
}
