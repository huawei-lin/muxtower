-- The owner's label for a machine (`nodes/labels.py`), kept on the hub: shown in place of its name, which stays
-- the key (session ids, routing, config). No row: the name is shown.
CREATE TABLE IF NOT EXISTS machine_labels (
    machine TEXT PRIMARY KEY,
    label TEXT NOT NULL
);
