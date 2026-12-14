"""The database is its owner's alone: a new file is 0600 (its WAL files too), the data folder it makes 0700, and an
older install's file others could read is made so."""

import stat
from pathlib import Path

from muxtower.infra.db import Database


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_a_new_database_and_the_folder_made_for_it_are_the_owners_only(tmp_path: Path) -> None:
    db = Database(tmp_path / "state" / "muxtower.db")
    db.migrate()
    assert _mode(tmp_path / "state") == 0o700
    assert _mode(db.path) == 0o600
    for suffix in ("-wal", "-shm"):
        wal = Path(f"{db.path}{suffix}")
        assert not wal.exists() or _mode(wal) == 0o600


def test_an_existing_database_others_could_read_is_made_the_owners_only(tmp_path: Path) -> None:
    path = tmp_path / "muxtower.db"
    Database(path).migrate()
    path.chmod(0o644)
    Database(path).migrate()
    assert _mode(path) == 0o600
    path.chmod(0o600)
    Database(path).migrate()  # already so: left as it is
    assert _mode(path) == 0o600
