from pydantic import BaseModel, Field

from muxtower.runtimes.models import AgentState

Answers = list[list[str]]  # the labels picked for each question of a prompt, in order
Typed = list[str | None]  # the owner's own words for each question, in order; None: none


class Approve(BaseModel):
    option: str | None = Field(default=None, description="option key to pick; default per runtime rules")
    answers: Answers | None = Field(
        default=None, description="for a prompt with `questions`: the labels picked for each question, in order"
    )
    typed: Typed | None = Field(
        default=None,
        description="for a prompt with `questions`: the owner's own answer to each question that takes one "
        "(`free_text`), in order, null for none; with `answers` (a single choice takes one or the other) and "
        "`expected`, which it needs. One line, never a label: a label goes in `answers`",
    )
    expected: str | None = Field(
        default=None, description="the request the owner saw (`PendingAction.request_id`): 409 when another waits now"
    )


class Deny(BaseModel):
    expected: str | None = Field(
        default=None, description="the request the owner saw (`PendingAction.request_id`): 409 when another waits now"
    )


class ApprovalResult(BaseModel):
    session_id: str
    state: AgentState
    option: str | None
