-- The session that started this one through MCP start_session (`sessions/marks.py`), or none: the owner did.
ALTER TABLE session_marks ADD COLUMN started_by TEXT
