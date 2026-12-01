"""What the app is told about a newer muxtower: at most one quiet line on the hub's row in Daemons."""

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class InstallKind(StrEnum):
    PIPX = "pipx"
    UV_TOOL = "uv_tool"
    PIP = "pip"
    UV_PIP = "uv_pip"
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


class UpdateState(BaseModel):
    enabled: bool = Field(description="this daemon looks for newer releases (`updates.check`, and not a node)")
    notice: UpdateNotice | None = Field(description="null: nothing to say (current, too recent, or dismissed)")
