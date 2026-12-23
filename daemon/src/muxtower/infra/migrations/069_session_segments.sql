-- Historical and active runtime segments for sessions that switch agents in place.
-- Each segment covers one contiguous seq range (start_seq, end_seq] in its runtime's transcript.
-- The current active segment has end_seq IS NULL until the session switches away or is archived.
CREATE TABLE IF NOT EXISTS session_segments (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id         TEXT NOT NULL,
    segment_index      INTEGER NOT NULL,
    runtime            TEXT NOT NULL,
    runtime_label      TEXT NOT NULL,
    agent_id           TEXT,
    transcript_path    TEXT,
    transcript_key     TEXT,
    launch_args        TEXT,
    account_binding    TEXT,
    start_seq          INTEGER NOT NULL DEFAULT 0,
    end_seq            INTEGER,
    switched_at        TEXT NOT NULL,
    from_runtime       TEXT,
    from_runtime_label TEXT,
    handoff_file       TEXT,
    handoff_mode       TEXT,
    handoff_summary    TEXT,
    handoff_status     TEXT,
    handoff_error      TEXT,
    handoff_prompt_id  TEXT,
    UNIQUE(session_id, segment_index)
);

CREATE INDEX IF NOT EXISTS idx_session_segments_session
    ON session_segments(session_id, segment_index);
