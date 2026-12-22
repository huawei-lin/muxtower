-- The message muxtower typed last into a pane, while nothing proves it was sent (`terminal/submit.py`): read back at
-- startup, so one left in the input box is still known as muxtower's own, never taken for the owner's draft.
-- `digest`: SHA-256 of its text without whitespace (never the text). `token`: how the box showed it, collapsed.
CREATE TABLE typed_inputs (
    session_id TEXT PRIMARY KEY,
    socket TEXT NOT NULL,
    pane_id TEXT NOT NULL,
    digest TEXT NOT NULL,
    lines INTEGER,
    chars INTEGER,
    images INTEGER NOT NULL,
    token TEXT
);
