import os
from pathlib import Path
from threading import Event

import pytest

from muxtower.sessions import folder_paths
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


def test_expired_paths_return_stale_while_one_worker_refreshes_them_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = FolderPaths(str(tmp_path))
    first, second = (tmp_path / name for name in ("first", "second"))
    targets = [tmp_path / name for name in ("before", "after")]
    for target in targets:
        target.mkdir()
    for path in (first, second):
        path.symlink_to(targets[0], target_is_directory=True)
        assert paths.resolve(str(path)) == str(targets[0])
        path.unlink()
        path.symlink_to(targets[1], target_is_directory=True)

    entered, release = Event(), Event()
    read = paths._read_path

    def delayed(path: str) -> None:
        if path == str(first):
            entered.set()
            release.wait(5)
        read(path)

    monkeypatch.setattr(paths, "_read_path", delayed)
    monkeypatch.setattr(folder_paths, "CACHE_SECONDS", -1)
    try:
        assert paths.resolve(str(first)) == str(targets[0])
        assert entered.wait(2)
        assert paths.resolve(str(second)) == str(targets[0])
        with paths._lock:
            first_ready = paths._pending[str(first)]
            second_ready = paths._pending[str(second)]
        assert not first_ready.is_set() and not second_ready.is_set()
    finally:
        release.set()
    assert first_ready.wait(2) and second_ready.wait(2)
    monkeypatch.undo()
    assert paths.resolve(str(first)) == str(targets[1])
    assert paths.resolve(str(second)) == str(targets[1])


def test_startup_warms_home_before_a_slow_first_folder_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    disk = tmp_path / "disk"
    disk.mkdir()
    (home / "projects").symlink_to(disk, target_is_directory=True)
    paths = FolderPaths(str(home))
    scan_entered, scan_release, path_entered, path_release = Event(), Event(), Event(), Event()
    scan, read = paths._read_home, paths._read_path

    def scan_home() -> None:
        scan_entered.set()
        scan_release.wait(5)
        scan()

    def read_path(path: str) -> None:
        if path == str(disk):
            path_entered.set()
            path_release.wait(5)
        read(path)

    monkeypatch.setattr(paths, "_read_home", scan_home)
    monkeypatch.setattr(paths, "_read_path", read_path)
    paths.warm_home()
    try:
        assert scan_entered.wait(2)
        with paths._lock:
            home_ready = paths._pending[None]
        assert not home_ready.is_set()
        scan_release.set()
        assert home_ready.wait(2)
        spelling = paths.choose([str(disk)])
        assert path_entered.wait(2)
        assert spelling.spell(str(disk)) == str(home / "projects")
    finally:
        scan_release.set()
        path_release.set()


def test_a_worker_that_cannot_start_leaves_the_queue_retryable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    disk = tmp_path / "disk"
    disk.mkdir()
    link = home / "projects"
    link.symlink_to(disk, target_is_directory=True)
    paths = FolderPaths(str(home))

    def refuse(_thread: folder_paths.threading.Thread) -> None:
        raise RuntimeError("can't start new thread")

    with monkeypatch.context() as patch:
        patch.setattr(folder_paths.threading.Thread, "start", refuse)
        assert paths.resolve(str(link)) == str(link)
        assert not paths._pending
    assert "Could not start the folder lookup worker" in caplog.text
    assert str(link) not in caplog.text
    assert paths.resolve(str(link)) == str(disk)


def test_the_worker_continues_after_an_unexpected_read_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    disk = tmp_path / "disk"
    disk.mkdir()
    link = home / "projects"
    link.symlink_to(disk, target_is_directory=True)
    broken = str(tmp_path / "broken")
    paths = FolderPaths(str(home))
    entered, release = Event(), Event()
    read = paths._read_path

    def faulty(path: str) -> None:
        if path == broken:
            entered.set()
            release.wait(5)
            raise RuntimeError(path)
        read(path)

    monkeypatch.setattr(paths, "_read_path", faulty)
    try:
        assert paths.resolve(broken) == broken
        assert entered.wait(2)
        assert paths.resolve(str(link)) == str(link)
        with paths._lock:
            ready = paths._pending[str(link)]
    finally:
        release.set()
    assert ready.wait(2)
    assert paths.resolve(str(link)) == str(disk)
    assert "Folder lookup failed" in caplog.text
    assert broken not in caplog.text
