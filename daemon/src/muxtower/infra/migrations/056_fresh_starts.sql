-- A fresh start under way (`sessions/fresh_start.py`): written before its runtime's clear command is typed, deleted once
-- its handover is sent or the attempt fails. Kept in the database so a daemon restart mid-way neither sends the
-- handover twice nor loses it: each row is settled at startup. `baseline_agent_id` is the session's agent id when
-- the command was typed (its conversation then), and `changed_at` is when its phase last changed.
CREATE TABLE fresh_starts (
    session_id TEXT PRIMARY KEY,
    typed_at TEXT NOT NULL,
    baseline_agent_id TEXT,
    previous_path TEXT,
    message TEXT NOT NULL,
    phase TEXT NOT NULL,
    changed_at TEXT NOT NULL
);
