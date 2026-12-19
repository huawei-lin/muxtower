-- Last model and effort chosen by the owner when starting a session on this machine, per runtime.
CREATE TABLE launch_prefs (
    runtime TEXT PRIMARY KEY,
    model TEXT NOT NULL DEFAULT '',
    effort TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
