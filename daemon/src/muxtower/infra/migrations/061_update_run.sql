-- The hub's last update run from the app (`updates/installer.py`): one row, its state as JSON. Saved before the
-- daemon starts again on the new version, so the new process can say whether it worked.
CREATE TABLE IF NOT EXISTS update_run (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    data TEXT NOT NULL
);
