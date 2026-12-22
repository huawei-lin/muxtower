-- The message muxtower typed last into a pane, while nothing proves it was sent (`terminal/submit.py`): read back at
-- startup, so one left in the input box is still known as muxtower's own, never taken for the owner's draft.
-- `digest`: a keyed hash of its text without whitespace (never the text). `token`: how the box showed it, collapsed.
-- `known`: it was recognised there. `unsent_at`: when it was given up on ("typed but not sent"): no key is pressed for
-- it after a restart either.
CREATE TABLE typed_inputs (
    session_id TEXT PRIMARY KEY,
    socket TEXT NOT NULL,
    pane_id TEXT NOT NULL,
    digest TEXT NOT NULL,
    lines INTEGER,
    chars INTEGER,
    images INTEGER NOT NULL,
    token TEXT,
    id TEXT NOT NULL,
    pushes INTEGER NOT NULL,
    known INTEGER NOT NULL,
    unsent_at TEXT
);
-- A task told undeliverable as its Enter was not taken: the message it was typed as (`typed_inputs.id`), so it is
-- set right when that message is sent after all.
ALTER TABLE team_tasks ADD COLUMN typed_id TEXT;
