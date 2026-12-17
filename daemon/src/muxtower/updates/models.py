"""What the app is told about a newer muxtower: at most one quiet line in Settings, by the hub."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class InstallKind(StrEnum):
    PIPX = "pipx"
    UV_TOOL = "uv_tool"
    PIP = "pip"
    UV_PIP = "uv_pip"
    BREW = "brew"
    UNKNOWN = "unknown"


class ImportantRelease(BaseModel):
    version: str
    reason: str = Field(description="why it matters, e.g. `security` or `data loss`")


class UpdateNotice(BaseModel):
    latest: str = Field(description="the newest release on PyPI")
    installed: str = Field(description="the muxtower this daemon runs")
    latest_released_at: datetime
    installed_released_at: datetime | None = Field(description="null: that version is not on PyPI")
    important: ImportantRelease | None = Field(
        description="the newest release after the installed one that fixes something serious (security, data loss)"
    )
    install: InstallKind = Field(description="how this muxtower was installed, as far as can be told")
    commands: list[str] = Field(description="the command that updates it; unknown: one per usual way")
    changes_url: str = Field(description="where to see the releases")


class Available(BaseModel):
    latest: str = Field(description="the newest final release on PyPI, newer than the installed one")
    can_install: bool = Field(description="the hub can install it itself (`POST /v1/update/install`)")
    cannot_install: str | None = Field(description="why not, when it cannot: the commands then do it by hand")
    commands: list[str] = Field(description="the command that updates it by hand; unknown: one per usual way")
    changes_url: str = Field(description="where to see the releases")


class RunState(StrEnum):
    FETCHING = "fetching"
    INSTALLING = "installing"
    VERIFYING = "verifying"
    RESTARTING = "restarting"
    DONE = "done"
    FAILED = "failed"


class UpdateRun(BaseModel):
    """One update the hub ran on itself, asked from the app: kept until the next one (one row)."""

    id: str
    version: str = Field(description="the release being installed")
    from_version: str = Field(description="the release it ran when asked")
    state: RunState
    started_at: datetime
    finished_at: datetime | None = None
    error: str | None = Field(default=None, description="why it failed (every URL cut to scheme://host)")
    rolled_back: bool = Field(default=False, description="the installed files were put back as they were")
    by: str = Field(description="the device that asked")


class InstallRequest(BaseModel):
    version: str = Field(min_length=1, max_length=32, description="the release `available.latest` names")


class UpdateState(BaseModel):
    enabled: bool = Field(description="this daemon looks for newer releases (`updates.check`, and not a node)")
    notice: UpdateNotice | None = Field(description="null: nothing to say (current, too recent, or dismissed)")
    available: Available | None = Field(
        default=None, description="a newer release exists (whatever its age or a dismissal): the hub page's button"
    )
    run: UpdateRun | None = Field(default=None, description="the update running, or the last one (for a while)")
    asked_at: datetime | None = Field(
        default=None, description="when the hub last looked on PyPI, answered or not (null: never, or off)"
    )
    answered_at: datetime | None = Field(
        default=None, description="when PyPI last answered: `asked_at` later than this means the last look failed"
    )
    stale: bool = Field(
        default=False,
        description="the last look is over an hour old: the hub's page asks again (`POST /v1/update/check`)",
    )
