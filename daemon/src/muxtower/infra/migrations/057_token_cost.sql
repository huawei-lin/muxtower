-- What the agent itself recorded a response cost (USD, `tokens/readers.py` Response.cost), where its reader records
-- one (OpenCode's step `cost`): shown before the estimate at the runtime's TOML prices. NULL: none recorded.
ALTER TABLE token_responses ADD COLUMN cost REAL;

-- An agent's store read before this column (its reader keeps a cursor: `after`) is read again from its start, so
-- what it recorded is kept for the responses counted already (each is the same response: counted once). Only its
-- cursor goes back: the row stays (an archived session's, never read again, keeps its thread and logs), with the
-- rest of its reader's state (its reading, peaks, observed compactions: read again, they stay as they are). Not
-- caught up until read to its end again, and no stamp of its files, so it is asked.
UPDATE token_logs
SET offset = 0, state = json_set(json_remove(state, '$.after', '$.stamp'), '$.caught_up', json('false'))
WHERE json_type(state, '$.after') = 'array';
