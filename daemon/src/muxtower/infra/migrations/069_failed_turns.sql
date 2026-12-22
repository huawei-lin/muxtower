-- The turn that failed last in a session, while nothing came after it (`sessions/failures.py`), as JSON: its kind, when,
-- the agent's own words (cut short) and code, and when its limit resets. Read back at startup, beside `hook_state`.
ALTER TABLE sessions ADD COLUMN failed_turn TEXT;
-- When a session whose last turn failed gets a held task all the same (`teams/releases.py`): the failure it is about,
-- how many releases in a row found it still failing, when the next is due (null: not by time), whether the owner
-- pressed Try again, when the last one went, and which change of its sign-in that was for.
CREATE TABLE task_releases (
    session_id TEXT PRIMARY KEY,
    since TEXT NOT NULL,
    step INTEGER NOT NULL,
    due_at TEXT,
    asked INTEGER NOT NULL,
    released_at TEXT,
    signed_in_at TEXT
);
-- A digest of the message a task was typed as, and the kind of error its turn failed with, once its sender was told.
ALTER TABLE team_tasks ADD COLUMN prompt TEXT;
ALTER TABLE team_tasks ADD COLUMN failed TEXT;
-- The failure its receiver was in as it was typed: when it happened, by the receiver's machine. A later one is its own.
ALTER TABLE team_tasks ADD COLUMN failed_before TEXT;
