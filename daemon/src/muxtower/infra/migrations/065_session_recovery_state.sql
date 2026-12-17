-- Preserve each session's true last-activity time across daemon restarts and recovery,
-- and remember whether it was actively busy when interrupted so auto-recovery can resume its work.
ALTER TABLE sessions ADD COLUMN last_active_at TEXT;
ALTER TABLE sessions ADD COLUMN interrupted_busy INTEGER NOT NULL DEFAULT 0;
UPDATE sessions
SET last_active_at = COALESCE(
    (SELECT finished_at FROM session_marks WHERE session_marks.session_id = sessions.id),
    created_at
)
WHERE last_active_at IS NULL;
