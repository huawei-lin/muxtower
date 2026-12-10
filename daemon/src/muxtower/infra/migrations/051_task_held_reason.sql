-- Why a held task waits (`teams/tasks.py`): prompt (its receiver waits on the owner) | input_box (its input box
-- holds text). NULL: not known, or it went.
ALTER TABLE team_tasks ADD COLUMN held_reason TEXT;
