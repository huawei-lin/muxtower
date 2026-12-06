"""Compare locally reported CLI login identities for Continue in terminal."""

from muxtower.errors import Conflict, ConflictCode


def check_login(source: str | None, target: str | None, label: str | None, machine: str) -> str | None:
    if source and target:
        if source.casefold() != target.casefold():
            raise Conflict(f"Ran on {source}; {machine} would use {target}.", code=ConflictCode.ACCOUNT_MISMATCH)
        return None
    return f"{machine} will use its default login ({label or 'not identified'})."
