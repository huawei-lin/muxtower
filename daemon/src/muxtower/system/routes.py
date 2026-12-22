from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from muxtower import __version__
from muxtower.agents.account_models import ACCOUNTS_DESCRIPTION, AccountInfo
from muxtower.auth.deps import CurrentDevice

router = APIRouter(prefix="/v1", tags=["system"])


class Health(BaseModel):
    status: str
    version: str


class Features(BaseModel):
    summaries: bool = Field(description="POST /v1/sessions/{id}/summary can make reply summaries")
    asr: bool = Field(description="POST /v1/asr turns speech into text")


class Me(BaseModel):
    lan_warnings: list[str] | None = Field(
        default=None, description="what LAN listeners lack now: fixed ones that failed at start, LAN mode's problems"
    )
    token_name: str
    daemon_name: str
    features: Features
    claude_login_expired: bool = Field(
        default=False,
        description="the Claude login this daemon reads Remote Control sessions with is missing or expired: "
        "those sessions (Claude Desktop's, the Claude app's) do not update until it is logged in again",
    )
    version: str | None = Field(default=None, description="the muxtower this daemon runs (null: an older one)")
    default_folder: str | None = Field(
        default=None, description="where a new session starts when given no folder ([sessions] default_cwd, else home)"
    )

    accounts: list[AccountInfo] | None = Field(default=None, description=ACCOUNTS_DESCRIPTION)
    home_folder: str | None = Field(default=None, description="the home directory on this machine")
    machine_label: str | None = Field(
        default=None, description="this machine's label (PATCH /v1/machines/{name}); null: show `daemon_name`"
    )


@router.get("/health")
def health() -> Health:
    return Health(status="ok", version=__version__)


@router.get("/me")
def me(request: Request, device: CurrentDevice) -> Me:
    """Lets a client check that its token works and learn the daemon's display name."""
    state = request.app.state
    features = Features(summaries=state.summaries.available, asr=state.asr.available)
    expired = bool(state.remote_control and state.remote_control.login_expired)
    return Me(
        lan_warnings=state.lan.warnings(),
        token_name=device.name,
        daemon_name=state.daemon_name,
        features=features,
        claude_login_expired=expired,
        version=__version__,
        default_folder=state.settings.sessions.folder(),
        home_folder=state.directory.folder_paths.home,
        accounts=state.sessions.account_infos(),
        machine_label=state.machine_labels.label(state.daemon_name),
    )
