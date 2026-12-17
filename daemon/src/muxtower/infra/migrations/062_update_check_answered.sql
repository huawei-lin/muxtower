-- The update check's last answered ask (`updates/`): `asked_at` counts every attempt, answered or not, so the app can
-- say "Up to date (checked …)" only from an answer, and that PyPI could not be reached otherwise.
ALTER TABLE update_check ADD COLUMN answered_at TEXT;
