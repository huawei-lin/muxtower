-- Team trust (`teamtrust/`). `conversed_at`: when the session's own transcript first held a message to its agent,
-- written after the session started: its agent got past its trust dialog (set by the daemon that runs it, only for
-- a runtime with a team_trust rule). NULL: not seen.
ALTER TABLE sessions ADD COLUMN conversed_at TEXT;

-- The hub's team folders: where a session of a project, of that runtime, got past trust (its `conversed_at`), on
-- that machine (`node`, '' for the hub's own). One row per session, written once with its project then: moving the
-- session to another project later brings nothing there, and a project rename renames them. Kept when the session is
-- archived or deleted.
CREATE TABLE team_folders (
    session_id TEXT PRIMARY KEY,
    project TEXT NOT NULL,
    runtime TEXT NOT NULL,
    node TEXT NOT NULL,
    folder TEXT NOT NULL,
    at TEXT NOT NULL
);
CREATE INDEX team_folders_by_project ON team_folders (project, runtime, node);

-- A project whose team trust the owner turned off (on is the default, kept as no row).
CREATE TABLE project_trust (
    project TEXT PRIMARY KEY,
    team_trust INTEGER NOT NULL
);

-- When the hub marked the sessions it had before team trust (`teamtrust/marks.py` backfill): once.
CREATE TABLE team_folders_backfill (
    done_at TEXT NOT NULL
)
