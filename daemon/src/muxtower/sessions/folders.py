"""Real-time filesystem directory completion for New session."""

import os
from pathlib import Path

from pydantic import BaseModel

MAX_FOLDERS = 30


class FolderSuggestions(BaseModel):
    folders: list[str]


def _subdirs(parent: Path, stem_lower: str, include_hidden: bool, limit: int) -> list[str]:
    found: list[str] = []
    try:
        entries = list(os.scandir(parent))
    except OSError:
        return found
    entries.sort(key=lambda e: e.name.lower())
    for entry in entries:
        name = entry.name
        if name.startswith(".") and not include_hidden:
            continue
        if stem_lower and not name.lower().startswith(stem_lower):
            continue
        try:
            if not entry.is_dir(follow_symlinks=True):
                continue
        except OSError:
            continue
        found.append(str(parent / name))
        if len(found) >= limit:
            break
    return found


def complete_folders(prefix: str = "", *, home: Path | None = None, limit: int = MAX_FOLDERS) -> list[str]:
    """Return matching existing directory paths on this machine for `prefix`."""
    base_home = (home or Path.home()).resolve()
    raw = prefix.strip()
    if not raw or raw == "~":
        return _subdirs(base_home, "", include_hidden=False, limit=limit)

    if raw == "~/" or raw.startswith("~/"):
        expanded = str(base_home / raw[2:])
        if raw.endswith("/"):
            expanded += "/"
    elif raw.startswith("~"):
        expanded = os.path.expanduser(raw)
    elif os.path.isabs(raw):
        expanded = raw
    else:
        expanded = str(base_home / raw)
        if raw.endswith("/"):
            expanded += "/"

    trailing_slash = expanded.endswith(os.sep) or (os.altsep is not None and expanded.endswith(os.altsep))
    if trailing_slash:
        parent = Path(expanded)
        return _subdirs(parent, "", include_hidden=False, limit=limit)

    target = Path(expanded)
    parent = target.parent
    stem = target.name
    include_hidden = stem.startswith(".")
    results = _subdirs(parent, stem.lower(), include_hidden=include_hidden, limit=limit)

    # If the typed path is itself an existing directory, also offer its immediate subdirectories
    # so users can keep drilling down without having to type a trailing slash first.
    exact = next((Path(r) for r in results if Path(r).name.lower() == stem.lower()), None)
    if exact is not None and len(results) < limit:
        seen = set(results)
        for child in _subdirs(exact, "", include_hidden=False, limit=limit - len(results)):
            if child not in seen:
                results.append(child)
                seen.add(child)
    return results
