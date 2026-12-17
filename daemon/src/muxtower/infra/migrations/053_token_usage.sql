-- Session token usage (`tokens/`): each model response a session's agent logged, once per log it is in (a resumed
-- conversation's copy shares its id: counted once per session), and how far each log was read. Kept so a restart,
-- or a log the agent removes or rotates, keeps what was counted. Token counts only: no text of the conversation.
CREATE TABLE IF NOT EXISTS token_responses (
    session_id TEXT NOT NULL,
    thread TEXT NOT NULL,       -- the agent's conversation (its log's id) the response was read in
    response_id TEXT NOT NULL,  -- the agent's id of it (Claude Code: message id, Codex: its running total)
    at TEXT NOT NULL,           -- ISO 8601, UTC
    model TEXT,
    input INTEGER NOT NULL,     -- uncached input
    cache_read INTEGER NOT NULL,
    cache_write INTEGER NOT NULL,
    output INTEGER NOT NULL,
    PRIMARY KEY (session_id, thread, response_id)
);
CREATE INDEX IF NOT EXISTS token_responses_at ON token_responses (session_id, at);

CREATE TABLE IF NOT EXISTS token_logs (
    session_id TEXT NOT NULL,
    path TEXT NOT NULL,
    thread TEXT NOT NULL,
    file_id TEXT NOT NULL,      -- device:inode: another file at the path is read from its start
    offset INTEGER NOT NULL,    -- bytes read, to the end of the last whole line
    state TEXT NOT NULL,        -- the reader's carry-over (JSON): the context reading and Codex's running totals
    read_at TEXT NOT NULL,
    PRIMARY KEY (session_id, path)
);
