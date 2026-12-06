"""Configuration and public metadata for machine-local agent accounts."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator

ACCOUNT_ID = r"^[a-z0-9][a-z0-9-]{0,39}$"


class AccountConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=ACCOUNT_ID)
    runtime: str = Field(min_length=1)
    config_dir: Path
    label: str | None = Field(default=None, min_length=1)

    @field_validator("id")
    @classmethod
    def reserved_id(cls, value: str) -> str:
        if value == "default":
            raise ValueError("account ID 'default' is reserved")
        return value

    @field_validator("config_dir")
    @classmethod
    def absolute_root(cls, value: Path) -> Path:
        root = value.expanduser()
        if not root.is_absolute():
            raise ValueError("account config_dir must be absolute")
        return root.resolve()


class AccountBinding(BaseModel):
    id: str = Field(pattern=ACCOUNT_ID)
    runtime: str
    root: Path
    label: str


class AccountInfo(BaseModel):
    id: str
    runtime: str
    label: str


ACCOUNTS_DESCRIPTION = "Absent means unsupported. An empty list means Default only."
