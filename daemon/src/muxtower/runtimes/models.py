from enum import StrEnum

from pydantic import BaseModel, Field

DEFAULT_RUNTIME = "claude-code"  # what starts when nothing names a runtime (a trigger's, MCP start_session)


class AgentState(StrEnum):
    NEEDS_PERMISSION = "needs_permission"  # a tool/command is waiting for approval
    NEEDS_ANSWER = "needs_answer"  # the agent asked a question
    NEEDS_TRUST = "needs_trust"  # workspace / MCP server trust prompt
    PLAN_REVIEW = "plan_review"  # a plan is waiting to be accepted
    ERROR = "error"
    BUSY = "busy"
    IDLE = "idle"
    UNKNOWN = "unknown"


class Queue(StrEnum):
    """The agent's queue of messages typed while it works, where it has keys to send them in at once."""

    NONE = "none"  # nothing waits, or the agent has no such keys
    DRAFT = "draft"  # a message waits, and text is typed in the terminal's input box, which the keys would send too
    READY = "ready"  # a message waits, and can be sent in now


ATTENTION_STATES = frozenset(
    {
        AgentState.NEEDS_PERMISSION,
        AgentState.NEEDS_ANSWER,
        AgentState.NEEDS_TRUST,
        AgentState.PLAN_REVIEW,
        AgentState.ERROR,
    }
)
APPROVABLE_STATES = ATTENTION_STATES - {AgentState.ERROR}

# The `kind` of a dialog the screen rules know only as one (a rule's `kind`): no tool call of the agent's,
# nothing its hooks report, so a hook saying it is idle does not end it. Its detail is its title.
DIALOG = "dialog"
# The `kind` of the agent's own panel that the owner opened (Claude Code's /config, /status, /usage…): a screen of
# its settings or figures, not a prompt. The agent asks nothing: its state stays what it is (idle, or working
# behind it), nothing notifies, nothing is read as choices; what is typed waits, as it would land in the panel.
PANEL = "panel"


class Option(BaseModel):
    """One numbered choice in a dialog, e.g. key "2", label "Yes, allow reads during this session"."""

    key: str
    label: str


class QuestionOption(BaseModel):
    label: str
    description: str | None = None
    preview: str | None = Field(default=None, description="a mockup shown beside the option (monospace, as is)")


class PendingQuestion(BaseModel):
    """One question of an agent's multiple-choice prompt (Claude Code's AskUserQuestion), all of whose
    questions are answered together (`Approve.answers`)."""

    question: str
    header: str | None = None
    multi_select: bool = Field(default=False, description="any number of its options may be picked")
    options: list[QuestionOption]


class ModeInfo(BaseModel):
    id: str
    label: str
    dangerous: bool = False
    menu_order: int | None = Field(
        default=None, ge=0, description="Menu order from 1, omitted for runtime order. Zero shows only when selected."
    )


class ModelInfo(BaseModel):
    id: str
    label: str


class EffortInfo(BaseModel):
    id: str
    label: str


class RuntimeInfo(BaseModel):
    name: str
    label: str = Field(default="", description='its name as people read it ("Claude Code"); the source of truth for it')
    icon: str | None = Field(
        default=None,
        description="its mark, a single-colour SVG: GET /v1/runtimes/icons/{icon} (named by its content, so it never "
        "changes); none: a generic mark",
    )
    binary: str
    available: bool
    has_hooks: bool
    headless: bool = False  # can also run without a terminal (Codex in muxtower's app-server)
    permission_modes: list[ModeInfo] = Field(default_factory=list, description="least to most permissive")
    default_mode: str = Field(default="agent", description='new sessions\' mode unless asked: "agent" adds none')
    supports_model: bool = Field(default=False, description="whether this runtime accepts a model choice at launch")
    models: list[ModelInfo] = Field(
        default_factory=list, description="known or discovered models for this runtime on this machine"
    )
    default_model: str | None = Field(
        default=None, description="last model chosen by the owner on this machine, or null for the agent's own default"
    )
    effort_levels: list[EffortInfo] = Field(
        default_factory=list, description="reasoning effort levels this runtime accepts at launch"
    )
    default_effort: str | None = Field(
        default=None,
        description="last effort level chosen by the owner on this machine, or null for the agent's own default",
    )
