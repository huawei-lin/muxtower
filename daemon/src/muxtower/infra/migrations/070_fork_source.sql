-- The conversation being copied can still be open in the new pane.
ALTER TABLE sessions ADD COLUMN fork_source_id TEXT;
UPDATE sessions AS child SET fork_source_id = (
    SELECT parent.agent_id FROM sessions AS parent
    WHERE parent.id = child.fork_of AND parent.runtime = child.runtime
      AND parent.agent_id IS NOT child.agent_id
) WHERE child.fork_of IS NOT NULL;
