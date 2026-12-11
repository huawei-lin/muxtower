-- The slash commands the owner sends to sessions, per runtime (`slash/`): kept on the hub, to suggest
-- again. Only the command and a short argument: no other message text. An argument is the owner's own
-- words: it becomes `text` only once the same full text was sent twice, and until then only its
-- HMAC-SHA256 is kept (`candidate`).
CREATE TABLE IF NOT EXISTS slash_commands (
    runtime TEXT NOT NULL,     -- the session's runtime id
    command TEXT NOT NULL,     -- the word after the slash: "compact" for /compact
    uses INTEGER NOT NULL,
    text TEXT NOT NULL,        -- what is offered: "/model opus", sent twice running ("/model" until then)
    candidate TEXT,            -- HMAC-SHA256 (hex, under the hub's key) of the latest full text with an
                               -- argument, never the text itself
    last_used TEXT NOT NULL,   -- ISO 8601, UTC
    PRIMARY KEY (runtime, command)
);
