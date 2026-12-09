"""What Continue in terminal says of a session: whether it can be continued, and how far it got."""

from enum import StrEnum

from pydantic import BaseModel, Field

from muxtower.errors import ConflictResponse


class ContinueStep(StrEnum):
    READY = "ready"  # it can be continued
    BLOCKED = "blocked"  # it cannot, now (`reason`): nothing was done
    CLOSING = "closing"  # being archived on the Claude account (the desktop app, claude.ai, the phone)
    STARTING = "starting"  # closed there; being resumed in a pane on its machine
    DONE = "done"  # it runs in that pane (`session_id`)
    FAILED = "failed"  # stopped (`reason`); `retry`: closed already, POST again starts it


class Continuation(BaseModel):
    step: ContinueStep
    login_notice: str | None = Field(default=None, description="which Default login the target will use")
    app_open: str | None = Field(
        default=None,
        description="ready, but the Claude app on its machine has it open: said before it is archived; POST with "
        "`wait_for_app` archives it anyway and waits a while for the app to let go",
    )
    conflict: ConflictResponse | None = None
    reason: str | None = Field(default=None, description="blocked or failed: why, said to the owner")
    machine: str | None = Field(default=None, description="the machine it is continued on")
    session_id: str | None = Field(default=None, description="done: the pane session it is now")
    retry: bool = Field(
        default=False, description="failed after it was closed on the Claude account: POST again starts it"
    )


class RestoreContinued(BaseModel):
    remote_id: str | None = Field(default=None, description="the Remote Control session's id; none: each one lost")


class RestoredContinued(BaseModel):
    session_ids: list[str] = Field(description="kept under Archived again, each with a Retry")


class ContinueRequest(BaseModel):
    wait_for_app: bool = Field(
        default=False,
        description="archive it even while the Claude app has it open (`Continuation.app_open`), then wait for the "
        "app to let go; without it such a session is refused (409) and nothing is done",
    )
