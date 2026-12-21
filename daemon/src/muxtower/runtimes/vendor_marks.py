"""Hub-local switch, on until the owner turns it off. The app substitutes a logo only for the corresponding
shipped shape, and only once the owner's own action (the switch, Download missing logos, `muxtower marks fetch`)
has downloaded it: the default fetches nothing."""

import fcntl
import hashlib
import os
import tempfile
from collections.abc import Callable
from functools import cached_property
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from muxtower.runtimes import vendor_sources
from muxtower.runtimes.icons import Icon, RuntimeIcons, _read_plain
from muxtower.runtimes.marks_client import static_icon
from muxtower.runtimes.spec import Runtime, load_runtimes


class Choice(BaseModel):
    enabled: bool


class Logo(BaseModel):
    shape: str
    icon: str
    presentation: Literal["legacy", "color", "mask"] = "legacy"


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
        self.urls = {name: source.url for name, source in vendor_sources.SOURCES.items()}

    @cached_property
    def builtins(self) -> dict[str, Runtime]:
        return load_runtimes(None)

    def read(self) -> Record:
        try:
            return Record.model_validate_json(_read_plain(self.record) or b"")
        except FileNotFoundError:
            # Never chosen: on by default, owning no file. Only a saved choice can turn it off.
            # Keep this before the clause below: a record that exists but cannot be read (empty, corrupt,
            # a link) stays off on purpose, as it may hide an explicit off.
            return Record(enabled=True)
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

    def _resolve(self, name: str, data: bytes, digest: str, shape: str) -> tuple[Icon, Logo]:
        source = vendor_sources.SOURCES.get(name)
        if source and digest == source.sha256:
            icon = source.display(data)
            return icon, Logo(shape=shape, icon=icon.id, presentation=source.presentation)
        # A record proves ownership only. Never lend another runtime its pin.
        if any(item.sha256 == digest for item in vendor_sources.SOURCES.values()):
            raise ValueError("mismatched vendor mark")
        icon = static_icon(data)
        logo = Logo(shape=shape, icon=icon.id)
        if source and digest == source.legacy_color_sha256:
            logo.presentation = "color"
        return icon, logo

    def _usable(self, name: str, data: bytes, digest: str, rt: Runtime) -> bool:
        if not rt.icon:
            return True
        try:
            self._resolve(name, data, digest, rt.icon.id)
            return True
        except (OSError, ValueError):
            return False

    def status(self, icons: RuntimeIcons) -> VendorMarks:
        unavailable = [rt.config.label or name for name, rt in self.builtins.items() if name not in self.urls]
        record = self.read()
        result = VendorMarks(enabled=record.enabled, logos={}, unavailable=unavailable, error=record.error)
        for name, rt in self.builtins.items():
            try:
                if not record.enabled or not rt.icon or not (data := self._owned(name, record)):
                    continue
                icon, logo = self._resolve(name, data, record.hashes[name], rt.icon.id)
                icons.add(icon)
                result.logos[name] = logo
            except (OSError, ValueError):
                result.error = result.error or "Could not read vendor logos."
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

    def _install(self, name: str, path: Path, old: Record, new: Record, *, replace: bool) -> None:
        source = vendor_sources.SOURCES[name]
        icon = source.verified(self.fetch(source.url).svg)
        # Record ownership before publishing the file. Keep the hashes of
        # earlier installs even if the process stops partway through the loop.
        pending = Record(enabled=True, hashes=old.hashes | new.hashes | {name: _hash(icon.svg)})
        _write(self.record, pending.model_dump_json().encode(), replace=True)
        _write(path, icon.svg, replace=replace)
        new.hashes[name] = pending.hashes[name]

    def _change(self, enabled: bool) -> None:
        old = self.read()
        new = Record(enabled=enabled)
        failed = []
        for name, rt in self.builtins.items():
            path = self._file(name)
            try:
                if data := self._owned(name, old):
                    digest = _hash(data)
                    if not enabled:
                        path.unlink()
                    elif name in self.urls and not self._usable(name, data, digest, rt) and not path.is_symlink():
                        self._install(name, path, old, new, replace=True)
                    else:
                        new.hashes[name] = digest
                elif enabled and name in self.urls and not os.path.lexists(path):
                    self._install(name, path, old, new, replace=False)
            except (ValueError, OSError):
                if name in old.hashes:
                    new.hashes[name] = old.hashes[name]
                failed.append(rt.config.label or name)
        if failed:
            action = "download" if enabled else "remove"
            new.error = f"Could not {action} logos for {', '.join(failed)}."
        _write(self.record, new.model_dump_json().encode(), replace=True)
