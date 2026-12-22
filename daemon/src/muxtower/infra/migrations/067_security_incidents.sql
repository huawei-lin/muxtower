-- Security incidents (`security/`): a burst of failed credentials kept as one incident. Never a presented
-- credential, a hash of one, a path or a header: counts, times and addresses only.
CREATE TABLE IF NOT EXISTS security_incidents (
    id                 INTEGER PRIMARY KEY,
    opened_at          TEXT NOT NULL,
    last_at            TEXT NOT NULL,
    closed_at          TEXT,
    attempts           INTEGER NOT NULL,
    by_kind            TEXT NOT NULL,  -- JSON: [{"kind": ..., "attempts": n}], written by muxtower
    peak_10min         INTEGER NOT NULL,
    peak_at            TEXT NOT NULL,
    other_attempts     INTEGER NOT NULL,
    addresses_distinct INTEGER NOT NULL,
    addresses_capped   INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_security_incidents_open ON security_incidents (closed_at);

CREATE TABLE IF NOT EXISTS security_incident_addresses (
    incident_id INTEGER NOT NULL REFERENCES security_incidents (id) ON DELETE CASCADE,
    address     TEXT NOT NULL,
    kind        TEXT NOT NULL,
    via_proxy   INTEGER NOT NULL,
    unforwarded INTEGER NOT NULL,
    attempts    INTEGER NOT NULL,
    first_at    TEXT NOT NULL,
    last_at     TEXT NOT NULL,
    PRIMARY KEY (incident_id, address)
);

-- What the owner was told of each incident, this daemon's and its nodes' (`daemon` '' for its own): the Todo
-- item, the last step pushed, whether the item was dismissed. Kept on the daemon that tells (the hub).
CREATE TABLE IF NOT EXISTS security_notices (
    daemon        TEXT NOT NULL,
    incident_id   INTEGER NOT NULL,
    inbox_item_id INTEGER,
    pushed_step   INTEGER NOT NULL,
    dismissed     INTEGER NOT NULL DEFAULT 0,
    told_at       TEXT NOT NULL,
    PRIMARY KEY (daemon, incident_id)
);

-- The incident a Todo item tells of, as last written (an `IncidentSummary`, written by muxtower).
ALTER TABLE inbox_items ADD COLUMN security_json TEXT;
