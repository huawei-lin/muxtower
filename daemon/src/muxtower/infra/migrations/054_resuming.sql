-- Sessions started again and not yet proven to run (`recovery/service.py`): an archived one's row, moved here
-- out of archived_sessions as it starts (its columns), or for an interrupted one only its id (`session` NULL).
-- A pane gone while its row is here puts it back where it was, and a minute of running deletes the row. Kept in
-- the database so a daemon restart within that minute loses nothing.
CREATE TABLE resuming (
    session_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    remote_id TEXT,
    session TEXT,
    transcript TEXT,
    items TEXT,
    archived_at TEXT,
    relaunch TEXT
);
