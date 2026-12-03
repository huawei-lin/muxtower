import os
from pathlib import Path
from threading import Event

import pytest

from muxtower.sessions.folder_paths import FolderPaths


def test_a_slow_mount_does_not_block_folder_spelling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = FolderPaths(str(tmp_path))
    cached = str(tmp_path / "cached")
    slow = str(tmp_path / "slow")
    assert paths.resolve(cached) == cached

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
        assert paths.resolve(slow) == slow
        assert entered.wait(2)
        assert paths.resolve(cached) == cached
        assert not resolved.is_set()
    finally:
        release.set()
        assert resolved.wait(2)


def test_a_link_under_home_cannot_rename_a_folder_already_under_home(tmp_path: Path) -> None:
    home = tmp_path / "home"
    repo = home / "projects" / "app"
    child = repo / "src"
    child.mkdir(parents=True)
    link = home / "current"
    link.symlink_to(repo, target_is_directory=True)

    paths = FolderPaths(str(home))
    for cwds in ([str(repo)], [str(link), str(child)], [str(child), str(link)]):
        spelling = paths.choose(cwds)
        assert spelling.spell(str(link)) == str(repo)
        assert spelling.spell(str(child)) == str(child)


@pytest.mark.parametrize("reverse", [False, True])
def test_links_outside_home_use_the_listing_and_keep_a_physical_cwd(tmp_path: Path, reverse: bool) -> None:
    home = tmp_path / "home"
    home.mkdir()
    repo = tmp_path / "app"
    child = repo / "src"
    child.mkdir(parents=True)
    link = tmp_path / "latest"
    link.symlink_to(repo, target_is_directory=True)

    paths = FolderPaths(str(home))
    assert paths.choose([str(repo)]).spell(str(repo)) == str(repo)
    assert paths.choose([str(link / "src")]).spell(str(repo)) == str(link)
    cwds = [str(child), str(link / "src")]
    if reverse:
        cwds.reverse()
    spelling = paths.choose(cwds)
    assert spelling.spell(str(repo)) == str(repo)
    assert spelling.spell(str(link / "src")) == str(child)
    assert paths.choose([str(repo)]).spell(str(repo)) == str(repo)


def test_an_off_disk_cwd_uses_the_home_link_a_session_used(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    disk = tmp_path / "disk"
    repo = disk / "app"
    repo.mkdir(parents=True)
    (home / "current").symlink_to(repo, target_is_directory=True)
    projects = home / "projects"
    projects.symlink_to(disk, target_is_directory=True)
    logical = projects / "app"
    paths = FolderPaths(str(home))
    for cwds in ([str(repo), str(logical)], [str(logical), str(repo)]):
        spelling = paths.choose(cwds)
        assert spelling.spell(str(repo)) == str(logical)
