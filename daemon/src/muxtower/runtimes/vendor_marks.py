"""Hub-local opt-in. The app substitutes a logo only for the corresponding shipped shape."""

import fcntl
import hashlib
import os
import tempfile
import tomllib
from collections.abc import Callable
from functools import cached_property
from importlib import resources
from pathlib import Path

from pydantic import BaseModel, Field

from muxtower.runtimes.icons import Icon, RuntimeIcons, _read_plain
from muxtower.runtimes.marks_client import static_icon
from muxtower.runtimes.spec import Runtime, load_runtimes


class Choice(BaseModel):
    enabled: bool


class Logo(BaseModel):
    shape: str
    icon: str


class VendorMarks(Choice):
    logos: dict[str, Logo]
    unavailable: list[str]
    error: str | None


class Record(Choice):
    hashes: dict[str, str] = Field(default_factory=dict)
    error: str | None = None


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write(path: Path, data: bytes, *, replace: bool = False) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".mark-", delete=False) as temp:
        try:
            temp.write(data)
            temp.flush()
            if replace:
                os.replace(temp.name, path)
            else:
                os.link(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


class Marks:
    def __init__(self, directory: Path, fetch: Callable[[str], Icon]) -> None:
        self.directory = directory
        self.record = directory / ".vendor-marks.json"
        self.fetch = fetch
        self.urls: dict[str, str] = tomllib.loads((resources.files("muxtower.runtimes") / "vendors.toml").read_text())

    @cached_property
    def builtins(self) -> dict[str, Runtime]:
        return load_runtimes(None)

    def read(self) -> Record:
        try:
            return Record.model_validate_json(_read_plain(self.record) or b"")
        except (OSError, ValueError):
            # Without a trustworthy record, every existing mark belongs to the owner.
            return Record(enabled=False)

    def _file(self, name: str) -> Path:
        return self.directory / f"{name}.svg"

    def _owned(self, name: str, record: Record) -> bytes | None:
        if name not in record.hashes:
            return None
        try:
            data = _read_plain(self._file(name))
        except FileNotFoundError:
            return None
        return data if data and _hash(data) == record.hashes[name] else None

    def status(self, icons: RuntimeIcons) -> VendorMarks:
        unavailable = [rt.config.label or name for name, rt in self.builtins.items() if name not in self.urls]
        result = VendorMarks(enabled=False, logos={}, unavailable=unavailable, error=None)
        try:
            record = self.read()
            result.enabled = record.enabled
            result.error = record.error
            for name, rt in self.builtins.items():
                if record.enabled and rt.icon and (data := self._owned(name, record)):
                    icon = static_icon(data)
                    icons.add(icon)
                    result.logos[name] = Logo(shape=rt.icon.id, icon=icon.id)
        except (OSError, ValueError):
            result.error = "Could not read vendor logos."
        return result

    def change(self, enabled: bool, icons: RuntimeIcons) -> VendorMarks:
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.directory, os.O_DIRECTORY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                if self.record.is_symlink():
                    raise ValueError("cannot replace a linked record")
                self._change(enabled)
            finally:
                os.close(fd)
        except (OSError, ValueError):
            return self.status(icons).model_copy(update={"error": "Could not save vendor logos."})
        return self.status(icons)

    def _change(self, enabled: bool) -> None:
        old = self.read()
        new = Record(enabled=enabled)
        failed = []
        for name, rt in self.builtins.items():
            path = self._file(name)
            try:
                if data := self._owned(name, old):
                    if enabled:
                        new.hashes[name] = _hash(data)
                    else:
                        path.unlink()
                elif enabled and name in self.urls and not os.path.lexists(path):
                    icon = self.fetch(self.urls[name])
                    # Record ownership before publishing the file. Keep the hashes of
                    # earlier installs even if the process stops partway through the loop.
                    pending = Record(enabled=True, hashes=old.hashes | new.hashes | {name: _hash(icon.svg)})
                    _write(self.record, pending.model_dump_json().encode(), replace=True)
                    _write(path, icon.svg)
                    new.hashes[name] = pending.hashes[name]
            except (ValueError, OSError):
                if name in old.hashes:
                    new.hashes[name] = old.hashes[name]
                failed.append(rt.config.label or name)
        if failed:
            action = "download" if enabled else "remove"
            new.error = f"Could not {action} logos for {', '.join(failed)}."
        _write(self.record, new.model_dump_json().encode(), replace=True)
