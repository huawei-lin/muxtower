-- The turn that failed last in a session, while nothing came after it (`sessions/failures.py`), as JSON: its kind, when,
-- the agent's own words (cut short) and code, and when its limit resets. Read back at startup, beside `hook_state`.
ALTER TABLE sessions ADD COLUMN failed_turn TEXT;
-- When a session whose last turn failed gets a held task all the same (`teams/releases.py`): the failure it is about,
-- how many releases in a row found it still failing, when the next is due (null: not by time), whether the owner
-- pressed Try again, and when the last one went.
CREATE TABLE task_releases (
    session_id TEXT PRIMARY KEY,
    since TEXT NOT NULL,
    step INTEGER NOT NULL,
    due_at TEXT,
    asked INTEGER NOT NULL,
    released_at TEXT
);
