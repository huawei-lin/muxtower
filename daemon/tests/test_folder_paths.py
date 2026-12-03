import os
from pathlib import Path
from threading import Event

import pytest

from muxtower.sessions.folder_paths import FolderPaths


def test_a_slow_mount_does_not_block_folder_spelling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = FolderPaths(str(tmp_path))
    cached = str(tmp_path / "cached")
    slow = str(tmp_path / "slow")
    assert paths.spell(cached) == cached

    entered, release, resolved = Event(), Event(), Event()
    original = os.path.realpath

    def realpath(path: Path) -> str:
        if str(path) == slow:
            entered.set()
            release.wait(5)
            resolved.set()
        return original(path)

    monkeypatch.setattr(os.path, "realpath", realpath)
    try:
        assert paths.spell(slow) == slow
        assert entered.wait(2)
        assert paths.spell(cached) == cached
        assert not resolved.is_set()
    finally:
        release.set()
        assert resolved.wait(2)
