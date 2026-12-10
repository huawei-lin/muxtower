-- The slash commands the owner sends to sessions, per runtime (`slash/`): kept on the hub, to suggest again.
-- Only the command and a short argument: no other message text.
CREATE TABLE IF NOT EXISTS slash_commands (
    runtime TEXT NOT NULL,     -- the session's runtime id
    command TEXT NOT NULL,     -- the word after the slash: "compact" for /compact
    uses INTEGER NOT NULL,
    text TEXT NOT NULL,        -- its last full text: "/model opus" (an argument of at most 100 characters)
    last_used TEXT NOT NULL,   -- ISO 8601, UTC
    PRIMARY KEY (runtime, command)
);
