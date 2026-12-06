-- push_notified is unused from this migration onward. Keep it for rollback to older daemons.
-- A later migration can remove it.
-- Notifications named in a clear may still be on the device. Keep them for later visible pushes.
CREATE TABLE push_clear_retry (
    sub_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    at REAL NOT NULL,
    PRIMARY KEY (sub_id, session_id)
);
