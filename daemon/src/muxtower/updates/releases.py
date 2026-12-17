"""Reading what was fetched: PyPI's JSON of the project, and the list of important releases. Pure: a field
missing or of another shape leaves that release out, never fails the rest."""

from datetime import UTC, datetime
from typing import Any

from muxtower.nodes.update import VERSION

MAX_REASON = 80


def _when(text: Any) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        found = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def final(version: str) -> bool:
    """A plain release (no a/b/rc/dev): the only kind offered."""
    found = VERSION.match(version)
    return found is not None and found[2] is None


def pypi_releases(data: Any) -> dict[str, datetime]:
    """Each final release that has a file not yanked → when its first file was uploaded."""
    releases = data.get("releases") if isinstance(data, dict) else None
    if not isinstance(releases, dict):
        return {}
    found: dict[str, datetime] = {}
    for version, files in releases.items():
        if not (isinstance(version, str) and final(version) and isinstance(files, list)):
            continue
        times = [
            when
            for f in files
            if isinstance(f, dict) and not f.get("yanked")
            if (when := _when(f.get("upload_time_iso_8601") or f.get("upload_time"))) is not None
        ]
        if times:
            found[version] = min(times)
    return found


def important_releases(data: Any) -> dict[str, str]:
    """`{"important": {"0.1.230": "security"}}` → version → reason (shortened)."""
    listed = data.get("important") if isinstance(data, dict) else None
    if not isinstance(listed, dict):
        return {}
    return {
        version: reason.strip()[:MAX_REASON]
        for version, reason in listed.items()
        if isinstance(version, str) and final(version) and isinstance(reason, str) and reason.strip()
    }


def wheel_digests(data: Any) -> dict[str, str]:
    """One release's JSON → each wheel's file name → its sha256 (anything of another shape left out)."""
    files = data.get("urls") if isinstance(data, dict) else None
    found: dict[str, str] = {}
    for f in files if isinstance(files, list) else []:
        if not isinstance(f, dict):
            continue
        name, digests = f.get("filename"), f.get("digests")
        sha = digests.get("sha256") if isinstance(digests, dict) else None
        if isinstance(name, str) and name.endswith(".whl") and isinstance(sha, str):
            found[name] = sha.lower()
    return found
