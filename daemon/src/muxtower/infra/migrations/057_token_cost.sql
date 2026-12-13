-- What the agent itself recorded a response cost (USD, `tokens/readers.py` Response.cost), where its reader records
-- one (OpenCode's step `cost`): shown before the estimate at the runtime's TOML prices. NULL: none recorded.
ALTER TABLE token_responses ADD COLUMN cost REAL;

-- An agent's store read before this column (its reader keeps a cursor: `after`) is read again from its start, so
-- what it recorded is kept for the responses counted already (each is the same response: counted once).
DELETE FROM token_logs WHERE json_type(state, '$.after') = 'array';
