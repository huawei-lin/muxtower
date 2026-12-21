-- Per-session side chat history (out-of-band questions asked alongside a session).
CREATE TABLE IF NOT EXISTS side_chat_messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    quote TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_side_chat_session_created
    ON side_chat_messages (session_id, created_at);

-- The earlier integrated version stored messages per session without a thread identity.
-- Retain those rows without making them visible to an unrelated thread in a reused session.
ALTER TABLE side_chat_messages ADD COLUMN thread TEXT NOT NULL DEFAULT '';
