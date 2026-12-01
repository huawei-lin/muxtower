-- The hub's look for newer muxtower releases (`updates/`): one row. What PyPI said last (each final release's
-- first upload), the releases marked important, when it last asked, and the owner's dismissal.
CREATE TABLE IF NOT EXISTS update_check (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    asked_at TEXT,
    releases TEXT NOT NULL DEFAULT '{}',  -- {"0.1.229": "2026-12-01T06:37:46+00:00", …}
    important TEXT NOT NULL DEFAULT '{}',  -- {"0.1.230": "security", …}
    dismissed_at TEXT,
    dismissed_latest TEXT  -- the newest release when dismissed: an important one after it ends the dismissal
);
