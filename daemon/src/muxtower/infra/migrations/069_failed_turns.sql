-- The turn that failed last in a session, while nothing came after it (`sessions/failures.py`), as JSON: its kind, when,
-- the agent's own words (cut short) and code, and when its limit resets. Read back at startup, beside `hook_state`.
ALTER TABLE sessions ADD COLUMN failed_turn TEXT;
