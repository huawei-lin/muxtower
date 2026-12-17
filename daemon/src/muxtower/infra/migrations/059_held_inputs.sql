-- The owner's messages held for a dialog, a login or a linked pane's next idle (`sessions/held.py`): kept so a restart
-- of the daemon loses none. In their order (`position`), `body` the message as sent (`SendInput`, JSON: text, images),
-- `automatic` 1 when it goes in by itself after the dialog, 0 when it waits for the owner. Deleted once sent or let
-- go, and with the session (archived: counted into its "not sent" notice first).
CREATE TABLE held_inputs (
    session_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    id TEXT NOT NULL,
    body TEXT NOT NULL,
    automatic INTEGER NOT NULL,
    PRIMARY KEY (session_id, position)
);

-- What else a session's held input carries: held during a login (`login`), the notice that a login let them go
-- (`login_notice`), and a linked pane's message whose send failed, kept for the owner to send again (`unsent_*`).
CREATE TABLE held_input_sessions (
    session_id TEXT PRIMARY KEY,
    login INTEGER NOT NULL,
    login_notice TEXT,
    unsent_id TEXT,
    unsent_at TEXT,
    unsent_body TEXT
)
