-- Triggers an agent makes (`create_trigger`) wait for the owner's approval. The owner's own, and every trigger
-- from before, are the owner's and approved.
ALTER TABLE triggers ADD COLUMN origin TEXT NOT NULL DEFAULT 'owner';  -- owner | agent
ALTER TABLE triggers ADD COLUMN origin_session TEXT;                   -- the agent's session
ALTER TABLE triggers ADD COLUMN approval TEXT NOT NULL DEFAULT 'approved';  -- pending | approved | rejected
ALTER TABLE triggers ADD COLUMN approval_by TEXT;
ALTER TABLE triggers ADD COLUMN approval_at TEXT;
-- sha256 of what was approved or rejected (name, instruction, action), NULL for one approved before it was kept.
ALTER TABLE triggers ADD COLUMN approved_hash TEXT;
UPDATE triggers SET approval_at = created_at;
