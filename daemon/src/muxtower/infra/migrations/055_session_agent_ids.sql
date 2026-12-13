-- The agent's own ids of the conversations a pane showed over its link (an OpenCode `ses_…`, the old ones after a
-- /new or a switch too), each the session's: its token usage goes on being read from each (`tokens/wiring.py`).
-- Apart from session_remote_ids, which hold Remote Control sessions only (bridges, former bridges, routing by id).
-- A linked pane's ids the list noted there before (its own agent id, or an archived copy that says it is no
-- Remote Control session) move here.
CREATE TABLE session_agent_ids (
    agent_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    seen_at TEXT NOT NULL
);

INSERT OR IGNORE INTO session_agent_ids (agent_id, session_id, seen_at)
SELECT r.remote_id, r.session_id, r.seen_at FROM session_remote_ids r
WHERE EXISTS (SELECT 1 FROM sessions s WHERE s.id = r.session_id AND s.agent_id = r.remote_id)
   OR EXISTS (
       SELECT 1 FROM archived_sessions a
       WHERE a.session_id = r.session_id AND a.remote_id = r.remote_id
         AND (json_extract(a.session, '$.capabilities.remote_control') = 0
              OR json_extract(a.session, '$.capabilities.linked_thread') = 1)
   );

DELETE FROM session_remote_ids WHERE remote_id IN (SELECT agent_id FROM session_agent_ids);
