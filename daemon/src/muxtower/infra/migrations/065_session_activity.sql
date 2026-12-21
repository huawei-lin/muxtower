-- Only observed activity. Older rows fall back to the last finished turn or creation.
ALTER TABLE sessions ADD COLUMN activity_at TEXT
