"""API schemas for sessions (what clients see)."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

from muxtower.runtimes.models import APPROVABLE_STATES, AgentState, Option, PendingQuestion, Queue
from muxtower.sessions.images import is_video, shown_images, shown_media
from muxtower.sessions.name_rules import SessionName
from muxtower.sessions.ports import SessionSource
from muxtower.shared.models import SharedFile
from muxtower.teams.heads import read_head
from muxtower.tokens.models import ModelInUse, SessionContext


class StateSource(StrEnum):
    HOOK = "hook"  # structured event from the agent
    SCREEN = "screen"  # a screen rule matched
    DEFAULT = "default"  # nothing matched; the runtime's default state
    # reported by the agent's own controller protocol (Remote Control, a Codex thread, a linked server)
    REMOTE = "remote"
    # The screen's, once a hook's "working" no turn end followed was dropped (`busy_stale_seconds`); or idle after
    # the owner stopped a turn, as a linked server said: no finished turn either way
    STALE_HOOK = "stale_hook"


class NotifyLevel(StrEnum):
    """Which push notifications a session sends, as the owner set it."""

    ALL = "all"  # when it needs the owner, and when it finishes a turn
    NEEDS = "needs"  # when it needs the owner: a prompt, or a finished turn whose summary asks for them
    OFF = "off"  # none


class TriggerAsk(BaseModel):
    """A trigger this session's agent made, waiting for the owner's approval (`triggers/`)."""

    id: str
    name: str
    instruction: str | None = Field(default=None, description="what its events ask the agent to do")


class ActiveTrigger(BaseModel):
    """An enabled, approved trigger delivering events to this session (`triggers/`)."""

    id: str
    name: str
    instruction: str | None = Field(default=None, description="what its events ask the agent to do")


class PendingAction(BaseModel):
    """What the agent is waiting for. tool_name/detail come from hooks, else the screen; options from the screen."""

    state: AgentState
    tool_name: str | None = None
    detail: str | None = None
    options: list[Option] = Field(default_factory=list)
    recommended: str | None = Field(default=None, description="option key approve picks when none is given")
    questions: list[PendingQuestion] = Field(
        default_factory=list,
        description="a multiple-choice prompt's questions, when known: answer them all at once with `answers`",
    )
    kind: str | None = Field(
        default=None,
        description="peer_message: a message from another agent session, held for the owner (`detail` is "
        "the message, `sender` who sent it); approve with its Deliver or Deny option, there is no default. "
        "dialog: a dialog of the agent's known only as one (`detail` its title). panel: the agent's own panel the "
        "owner opened (its settings, status, usage), asking nothing: the state is the agent's, nothing needs the "
        "owner, no options; deny closes it (Esc), and what is typed waits until it closes",
    )
    sender: str | None = Field(default=None, description="peer_message: who sent it, as the dialog says")
    note: str | None = Field(
        default=None,
        description="why muxtower did not answer it for the owner, where it could have (team trust: a folder of the "
        "team's own repository, `teamtrust/`)",
    )
    resets_at: datetime | None = Field(
        default=None,
        description="a usage limit the agent shows: when it lifts, as its screen says (read in that machine's local "
        "time); null: not said",
    )
    takes_text: bool | None = Field(default=None, description="the dialog has a focused text field")
    login: bool | None = Field(default=None, description="the dialog belongs to an authentication flow")
    request_id: str | None = Field(
        default=None,
        description="the agent's own id for this request, where it gives one (a linked server's): send it back as "
        "`expected` with approve or deny, which then answer it only if it is still the one waiting (else 409)",
    )

    @model_validator(mode="after")
    def _options_only_when_asked(self) -> "PendingAction":
        """Choices only while something asks (a permission, a question, trust, a plan): an error or any other state
        has none, whatever built it (a screen rule, a hook, a node, a source), so nothing can type a stray line
        (an echoed prompt read as a menu) back into the agent."""
        if self.options and self.state not in APPROVABLE_STATES:
            self.options = []
            self.recommended = None
        return self


class Listing(StrEnum):
    """How a session is listed (`Session.listing`): the one place this is decided."""

    LISTED = "listed"  # in the lists: it runs, or waits to be started again
    HIDDEN = "hidden"  # the owner hid it: out of the lists, still there
    ARCHIVED = "archived"  # ended and kept: the app's Archived


class Placement(BaseModel):
    """Where the owner says a session runs, over what its source reports; empty fields are not placed."""

    machine: str | None = Field(default=None, max_length=80, description="a machine, as the lists name it")
    folder: str | None = Field(default=None, max_length=500, description="a folder: a path, ~ for home")


class DetectedFolder(BaseModel):
    folder: str | None = Field(description="the folder its log names, to place it there; null when none")


class TurnSummary(BaseModel):
    """A short account of the latest turn, written by the agent's platform (Remote Control) or by us."""

    status: str | None = Field(default=None, description="e.g. completed, working, blocked")
    detail: str | None = Field(default=None, description="one line: where the work stands")
    recent: str | None = Field(default=None, description="one or two sentences: what just happened")
    needs: str | None = Field(default=None, description="what the agent needs from the owner, if anything")
    noteworthy: bool = False


class SessionRole(StrEnum):
    CONCIERGE = "concierge"  # the owner's assistant: talk to it, it talks to the others


class FreshStartPhase(StrEnum):
    CLEARING = "clearing"
    HANDING_OVER = "handing_over"


class FreshStartMessage(BaseModel):
    """What a fresh start tells the session once its conversation is empty, as it will be sent."""

    session_id: str
    message: str


class Capabilities(BaseModel):
    """What a client may offer for this session (sources differ)."""

    screen: bool = Field(description="a terminal screen can be shown (GET /screen)")
    conversation: bool = Field(description="structured conversation items exist (GET /conversation)")
    keys: list[str] = Field(description="tmux key names input accepts; empty = any")
    resize: bool
    terminate: bool = Field(description="it can be stopped (DELETE); for an archived one: deleted from the archive")
    rename: bool
    archive: bool = Field(default=False, description="it can be archived: ended, and kept to read (POST /archive)")
    archive_ends: bool = Field(
        default=True,
        description="archiving ends it; false: it runs where muxtower cannot end it (Claude's desktop app), and "
        "archiving it only hides it here (`sessions/endable.py`)",
    )
    place: bool = Field(
        default=False, description="where it runs can be set by the owner or detected from its log (/placement)"
    )
    images: bool = Field(default=False, description="a message to it may carry images (SendInput.images)")
    holds_dialog_input: bool = Field(
        default=False,
        description="a message sent while a choice dialog shows is held until it closes (input answers 202, "
        "`held_inputs`); for a runtime that sends text into its dialogs, true only while one that holds it shows",
    )
    bang_commands: bool = Field(default=False, description="its prompt runs a line starting with ! as a shell command")
    shell_prefixes: list[str] = Field(
        default_factory=list,
        description="what its prompt runs as a shell command when input starts with it (`!`): muxtower refuses "
        "such text from anyone but the owner",
    )
    submit_checked: bool = Field(
        default=False,
        description="a message typed into it is confirmed as submitted (its runtime's `[submit]`): one whose Enter "
        "was not taken is said in `unsent`; false (an older daemon too): nothing tells, only its conversation does",
    )
    left_backgrounds: bool = Field(
        default=False, description="the Left key at its empty prompt moves the conversation to the background"
    )
    digits_pick: bool = Field(
        default=False,
        description="its dialogs pick an option by its number (its runtime's `[approve] digits_pick`): a digit sent "
        "as a key while one shows answers it; false (an older daemon too): digits are not offered as keys",
    )
    headless: bool = Field(
        default=False,
        description="it runs without a terminal, started by muxtower in the agent's own app-server (its source says)",
    )
    archive_ends_agent_history: bool = Field(
        default=False,
        description="archiving archives the thread in the agent's own service (`runtime_label`), which ends it",
    )
    interrupt: bool = Field(
        default=False,
        description="what it is doing can be stopped (POST /interrupt): its source can, or its runtime says how",
    )
    fresh_start: bool = Field(
        default=False,
        description="it can start an empty conversation in place, told its role after (POST /fresh-start): its runtime "
        "has a clear command, it runs in a pane with hooks; false from a daemon before this field",
    )
    linked_thread: bool = Field(
        default=False,
        description="with `remote_id`: the link is a thread of the agent's own shared server (messages go there, "
        "archiving closes only the pane), not Remote Control",
    )
    remote_control: bool | None = Field(
        default=None,
        description="it is (or its pane is also) a Claude Remote Control session: archiving ends it there too. "
        "null: not said (a daemon before this field: then `remote_id` without `linked_thread` meant it)",
    )
    resume: bool = Field(
        default=False,
        description="an archived session that can be started again with its conversation (POST /resume); when it "
        "cannot, `Session.resume_blocked` says why",
    )
    continue_terminal: bool = Field(
        default=False,
        description="a Remote Control session only (the Claude app's, claude.ai's) that can be continued in a "
        "muxtower terminal on its machine (POST /continue); when not now, `Session.continue_blocked` says why",
    )
    side_chat: str | None = Field(
        default=None,
        description="Opaque current thread key for /side-chat, absent if unavailable",
    )
    fork: bool = Field(
        default=False,
        description="a new independent session can be forked from this conversation (POST /fork)",
    )
    reconfigure: bool = Field(
        default=False,
        description="launch options (permission mode, model, effort, extra args) can be changed mid-session",
    )

    @field_validator("side_chat", mode="before")
    @classmethod
    def _coerce_legacy_bool_side_chat(cls, value: object) -> object:
        # Old archives and node reports used a flag. Neither boolean identifies a thread we can address.
        return None if isinstance(value, bool) else value


class ResumeBlock(BaseModel):
    """Why an archived session cannot be started again (`recovery/service.py`)."""

    code: Literal["transcript", "offline", "folder", "not_ours", "runtime"] = Field(
        description="transcript: its conversation is gone; offline: its machine is; folder: its folder is gone "
        "(another may be given: POST /resume with cwd); not_ours: muxtower never ran it (Claude's desktop app, "
        "Remote Control only); runtime: its agent cannot be resumed here"
    )
    reason: str = Field(description="said to the owner as it is")


class GitPlace(BaseModel):
    """Where a session's folder sits in git, read on the machine it runs on."""

    repo: str = Field(description="the repository's main folder, which its worktrees share")
    worktree: str = Field(description="the top folder of the worktree the session is in (`repo` for the main one)")
    branch: str | None = Field(default=None, description="null: detached")
    remote: str | None = Field(default=None, description="its origin as owner/repo")


class AlsoWriting(BaseModel):
    """Another session of this machine that wrote in the same git worktree lately (`writes/`)."""

    worktree: str
    session_id: str
    name: str
    files: list[str] = Field(description="written by both, relative to the worktree")


class HeldInputDelivery(StrEnum):
    AUTO = "auto"
    OWNER = "owner"


class HeldInputView(BaseModel):
    id: str
    delivery: HeldInputDelivery


class UnansweredPrompt(BaseModel):
    """The owner's last message, whose turn ended with no reply (Remote Control's log): sent again by Retry."""

    text: str
    at: datetime | None = None
    images: int = Field(default=0, description="pictures sent with it, which Retry does not send again")


class UnsentInput(BaseModel):
    """The owner's message typed into its agent's input box, still there after its Enter and one more
    (`terminal/submit.py`): typed but not sent. POST …/unsent/{id}/send presses Enter alone; DELETE lets it be."""

    id: str
    at: datetime


class Session(BaseModel):
    id: str
    name: str
    runtime: str
    runtime_label: str | None = Field(
        default=None,
        description="a display convenience: its runtime's label (RuntimeInfo.label, the source of truth), copied "
        "so a client needs no runtimes call; absent from an older daemon: show `runtime`",
    )
    runtime_icon: str | None = Field(
        default=None,
        description="its runtime's mark (RuntimeInfo.icon), copied like runtime_label: GET /v1/runtimes/icons/{id} "
        "on the daemon that listed it; none: a generic mark",
    )
    cwd: str = Field(description="the working directory as reported by the agent or its source, used for operations")
    folder_cwd: str | None = Field(
        default=None, description="the folder spelling for display and grouping, otherwise cwd"
    )
    source: SessionSource
    machine: str | None = Field(default=None, description="where it runs, as the owner named it")
    machine_label: str | None = Field(
        default=None,
        description="its machine's label (PATCH /v1/machines/{name}), shown in place of `machine`, which stays the "
        "key: filters, routing, ids. Null: show `machine`",
    )
    origin: str | None = Field(default=None, description="where it was started: cli, desktop_app, android…")
    tmux_socket: str | None = Field(default=None, description='tmux server: "default" or a -L socket name')
    tmux_session: str | None = None
    tmux_pane: str | None = Field(default=None, description="pane id, e.g. %12, for attaching to the exact pane")
    capabilities: Capabilities
    alt_screen: bool = Field(
        default=False,
        description="draws full screen (alternate screen): tmux keeps no scrollback, see the conversation",
    )
    terminal_attached: bool = Field(
        default=False,
        description="a terminal is attached to its tmux session, so someone may be watching it at its own size",
    )
    in_background: bool = Field(
        default=False,
        description="its agent moved the conversation to a background process of its own (Claude Code's ← on "
        "an empty prompt): it runs on there, its Remote Control session and transcript with it; its terminal "
        "shows Claude Code's agents view, where Enter opens it again",
    )
    suggestion: str | None = Field(
        default=None,
        description="the prompt its agent suggests in its empty input line after a turn (Claude Code's faint "
        "one): sent as it is with POST …/suggestion; only while it waits at its prompt",
    )
    queue: Queue = Field(
        default=Queue.NONE,
        description="whether a message waits in its agent's queue while it works: `ready` goes in at once with "
        "POST …/send-now; `draft` first needs the terminal's input box cleared (it would be sent too); always "
        "`none` for an agent without such keys",
    )
    goal: str | None = Field(default=None, description="current session goal or its visible status, for display only")
    background_tasks: list[str] = Field(
        default_factory=list,
        description="running background tasks, timers, shells, or subagents currently shown in the terminal's "
        "status area, surfaced in the conversation view",
    )
    held_inputs: list[HeldInputView] = Field(default_factory=list, description="the owner's messages held for a dialog")

    login_input_notice_id: str | None = Field(default=None, description="identifies a login discard notice")
    held_not_sent: int = Field(
        default=0,
        description="an archived session's: how many of the owner's held messages (`held_inputs`) were waiting when "
        "it was archived, never sent (an archived session takes no input); 0 for one archived with none",
    )
    unsent: UnsentInput | None = Field(
        default=None,
        description="the owner's last message sits in its agent's input box, typed but not sent (its Enter was not "
        "taken, nor one more); gone once the box changes",
    )
    unanswered: UnansweredPrompt | None = Field(
        default=None, description="its last turn ended with no reply to the owner's last message: that message"
    )
    fresh_start: FreshStartPhase | None = Field(
        default=None,
        description="a fresh start under way: its clear command typed, waiting for the new conversation (`clearing`), "
        "then for it to be ready for the handover (`handing_over`). Meanwhile nothing else is typed into it",
    )
    context: SessionContext | None = Field(
        default=None,
        description="how full its agent's context is (`GET …/usage` for the rest); null: unknown, or its runtime "
        "reads no usage, or its machine's muxtower is older",
    )
    in_use: ModelInUse | None = Field(
        default=None,
        description="the model it works with now and its effort, also when picked inside its agent (`model` and "
        "`effort` are only what it was started with); null: not known yet, or its machine's muxtower is older",
    )
    role: SessionRole | None = None
    remote_id: str | None = Field(
        default=None,
        description="the controller session of this agent (Claude Code's Remote Control session, a Codex thread "
        "of the shared app-server), when it has one; listed once, under this id",
    )
    summary: TurnSummary | None = None
    reply_summary: str | None = Field(
        default=None, description="a few lines condensing last_message, once the hub has made them (long replies)"
    )
    unread: bool = Field(
        default=False, description="finished a turn (or has news) since the owner last looked, or marked unread"
    )
    finished_at: datetime | None = Field(default=None, description="when it last finished a turn")
    output_at: datetime | None = Field(
        default=None,
        description="when the agent last said or did something (a reply, a tool call, the end of a turn), where "
        "its source tells; unread is about output after the owner last looked, not about other events "
        "(updated_at moves with those too: a reconnect, a restart)",
    )
    hidden: bool = Field(default=False, description="the owner hid it: kept out of the lists and done notifications")
    pinned: bool = Field(default=False, description="the owner pinned it: listed above the others")
    notify: NotifyLevel = Field(default=NotifyLevel.ALL, description="which push notifications it sends")
    auto_read: bool = Field(
        default=False,
        description="its finished turns never make it unread: marked read as each ends (what needs the owner "
        "still shows)",
    )
    placement: Placement | None = Field(
        default=None, description="where the owner placed it; `machine` and `cwd` already follow it"
    )
    archived_at: datetime | None = Field(
        default=None, description="when the owner archived it: it no longer runs, its conversation stays readable"
    )
    node: str | None = Field(
        default=None, description="the node (another daemon joined to this one) it is reached through"
    )
    resume_blocked: ResumeBlock | None = Field(
        default=None, description="an archived session that cannot be started again: why (`capabilities.resume`)"
    )
    continue_blocked: str | None = Field(
        default=None,
        description="why it cannot be continued in a terminal now (`capabilities.continue_terminal`); its "
        "transcript is checked only when asked (GET /continue)",
    )
    fork_of: str | None = Field(
        default=None, description="the session it was forked from, as listed here (a side chat's too)"
    )
    side_chat: bool = Field(
        default=False, description="something asked on the side of `fork_of` (Claude desktop's side chat)"
    )
    sleeping: bool = Field(default=False, description="Sending a message wakes this idle session.")
    interrupted_at: datetime | None = Field(
        default=None, description="its machine restarted under it: kept to be resumed or removed (`/v1/recovery`)"
    )
    conversed_at: datetime | None = Field(
        default=None,
        description="when its own transcript first held a message to its agent, after it started: its agent got past "
        "its trust dialog (set only for a runtime with one; null: not seen, or a daemon from before)",
    )
    team_role: str | None = Field(default=None, description="what it is for in its team (free text; `teams/`)")
    team_note: str | None = Field(default=None, description="one more line about its team role")
    project: str | None = Field(
        default=None,
        description="its project, as its team record keeps it (`my_team` says the same): set by an agent or the "
        "owner, else worked out once from git when it was first seen (`project_auto`); null until then",
    )
    agent_name: str | None = Field(
        default=None, description="the name its agent gives it (Claude Code's title), offered when renaming"
    )
    project_auto: bool = Field(default=False, description="`project` was worked out by muxtower, not set")
    permission_mode: str | None = Field(default=None, description="the permission mode it was started in, if one")
    model: str | None = Field(default=None, description="the explicit model it was started with, if one")
    effort: str | None = Field(default=None, description="the explicit reasoning effort it was started with, if one")
    extra_args: list[str] = Field(
        default_factory=list,
        description="extra CLI arguments it was started with beyond permission mode, model, and effort",
    )
    project_anchor: str | None = Field(
        default=None,
        description="where its project sits in its device's folder tree: the main folder of the repository most "
        "of the project's sessions there run in, else their folder (`sessions/anchors.py`); null: at the top",
    )
    project_source: Literal["set", "git remote", "git root", "folder"] | None = Field(
        default=None,
        description="where `project` came from: set by an agent or the owner, or worked out from its git remote, "
        "its repository's folder, or (outside git) its folder; the lists place it by its folder in that last case",
    )
    also_writing: list[AlsoWriting] = Field(
        default_factory=list,
        description="other running sessions here that wrote files in the same worktree within the last minutes "
        "(file-editing tools only, not Bash): a hint, nothing is held back",
    )
    working_dir: str | None = Field(
        default=None,
        description="where the agent works now, when that is inside `cwd` and not it (where it started, which "
        "is where it is listed)",
    )
    git: GitPlace | None = Field(default=None, description="its folder's repository; null outside one, or elsewhere")
    on_host: bool = Field(default=False, description="its agent runs on the daemon that lists it")
    offline: bool = Field(
        default=False, description="its node is not connected: the last known view, read only until it is back"
    )
    account: str | None = Field(
        default=None, description='the account its agent runs as, as far as known (an email, or "API key")'
    )
    account_id: str | None = Field(default=None, description="machine-local CLI account ID; null uses Default")
    state: AgentState
    state_source: StateSource
    matched_rule: str | None
    needs_attention: bool
    pending: PendingAction | None
    trigger_approvals: list[TriggerAsk] = Field(
        default_factory=list,
        description="triggers its agent made that wait for the owner's approval (listed by the hub): the session "
        "needs the owner while any does, as with `needs_attention`, though its agent is not held up by it",
    )
    active_triggers: list[ActiveTrigger] = Field(
        default_factory=list,
        description="enabled, approved triggers delivering to this session (listed by the hub): display-only "
        "indicator that an external monitor or webhook watches this session even while it is idle",
    )
    last_message: str | None
    auto_approve: bool
    can_auto_approve: bool
    handoff_status: Literal["pending_wake", "syncing", "synced", "failed"] | None = Field(
        default=None,
        description="cross-agent switch context handoff status when switching agents in place (absent when none)",
    )
    runtime_history: list[str] = Field(
        default_factory=list,
        description="other runtimes this session previously ran on and can natively resume when switching back",
    )
    created_at: datetime
    updated_at: datetime

    @property
    def folder(self) -> str:
        return self.folder_cwd or self.cwd

    @field_validator("held_inputs", mode="before")
    @classmethod
    def read_legacy_held_ids(cls, value: object) -> object:
        # Older snapshots may contain plain ids. Never infer that one can go automatically.
        if isinstance(value, list):
            return [
                {"id": item, "delivery": HeldInputDelivery.OWNER} if isinstance(item, str) else item for item in value
            ]
        return value

    @computed_field(  # type: ignore[prop-decorator]
        description="it waits for the owner: its agent is stopped on a prompt (`needs_attention`), or a trigger "
        'its agent made waits for approval (`trigger_approvals`). What every "needs you" goes by'
    )
    @property
    def needs_you(self) -> bool:
        return self.needs_attention or bool(self.trigger_approvals)

    @model_validator(mode="after")
    def _sleep_is_not_a_restart(self) -> "Session":
        # A stopped pane's timestamp belongs to its local recovery record. Older clients count
        # every non-null interrupted_at in the restart banner, including cached node reports.
        if self.sleeping:
            self.interrupted_at = None
        return self

    @property
    def pane_stopped(self) -> bool:
        return self.sleeping or self.interrupted_at is not None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def listing(self) -> Listing:
        """How it is listed: archived wins over hidden (an archived session is never hidden)."""
        if self.archived_at:
            return Listing.ARCHIVED
        return Listing.HIDDEN if self.hidden else Listing.LISTED


class CreateSession(BaseModel):
    model_config = ConfigDict(extra="forbid")
    runtime: str
    resume: str | None = Field(default=None, description="native conversation ID to resume with its known account")
    account_id: str | None = Field(
        default=None, description="machine-local CLI account ID; absent or null uses Default or inherits on resume"
    )
    cwd: str | None = Field(
        default=None, description="its folder; none: the machine's default ([sessions] default_cwd)"
    )
    create_cwd: bool | None = Field(
        default=None, description="create `cwd` (and missing parents) when it does not exist yet"
    )
    name: SessionName | None = None
    args: list[str] = Field(default_factory=list, description="extra arguments for the agent binary")
    prompt: str | None = Field(
        default=None, max_length=100_000,
        description="its first message, given after every option (`--`): any length, lines and characters",
    )  # fmt: skip
    headless: bool = Field(
        default=False, description="run it without a terminal, where the runtime can (`RuntimeInfo.headless`)"
    )
    node: str | None = Field(default=None, description="start it on this node instead of here (GET /v1/nodes)")
    permission_mode: str | None = Field(
        default=None,
        description='one of its runtime\'s `permission_modes`, or "agent" (its own settings); null: the configured '
        "default (`launch.<runtime>_mode`)",
    )
    model: str | None = Field(
        default=None,
        max_length=200,
        description='model id or alias for this session; "" or "agent" uses the agent\'s own default',
    )
    effort: str | None = Field(
        default=None,
        max_length=64,
        description='reasoning effort level for this session; "" or "agent" uses the agent\'s own default',
    )


class ForkSession(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: SessionName | None = Field(
        default=None, description="name for the forked session; omitted derives `<parent> (fork)`"
    )
    prompt: str | None = Field(
        default=None,
        max_length=100_000,
        description="optional first message for the forked session",
    )
    cwd: str | None = Field(
        default=None, description="optional working directory override; omitted inherits the parent's folder"
    )
    permission_mode: str | None = Field(
        default=None,
        description='optional permission mode override (`permission_modes` id or "agent"); omitted inherits the parent',
    )


class HideSession(BaseModel):
    hidden: bool = True


class PinSession(BaseModel):
    pinned: bool = True


class SessionNotify(BaseModel):
    level: NotifyLevel


class AutoRead(BaseModel):
    auto_read: bool = Field(description="mark its finished turns read as they end")


class MarkRead(BaseModel):
    read: bool = Field(default=True, description="false marks it unread, to come back to")


class UpdateSession(BaseModel):
    name: SessionName | None = Field(default=None, min_length=1, max_length=80)
    auto_approve: bool | None = None


class ReconfigureSession(BaseModel):
    model_config = ConfigDict(extra="forbid")
    runtime: str | None = Field(
        default=None,
        max_length=64,
        description="target runtime name to switch this session to in place with context handoff; null keeps current",
    )
    permission_mode: str | None = Field(
        default=None,
        description='one of its runtime\'s `permission_modes`, or "agent" (its own settings); null keeps current',
    )
    model: str | None = Field(
        default=None,
        max_length=200,
        description='model id or alias, or ""/"agent" for the agent\'s default; null keeps current',
    )
    effort: str | None = Field(
        default=None,
        max_length=64,
        description='one of its runtime\'s `effort_levels`, or ""/"agent" for the agent\'s default; null keeps current',
    )
    args: list[str] | None = Field(
        default=None,
        description="replacement extra CLI arguments for the agent; null keeps current extra arguments",
    )


class ConversationItemKind(StrEnum):
    PROMPT = "prompt"  # what the owner (or another controller) sent
    REPLY = "reply"  # the agent's prose
    TOOL = "tool"  # a tool call, with a one-line detail
    APPROVAL = "approval"  # a permission prompt and how it ended
    QUESTION = "question"  # a question to the owner and how it ended
    RESULT = "result"  # the end of a turn
    NEXT_STEP = "next_step"  # the agent's closing recap, its question and replies to pick (Claude desktop)
    SHARED = "shared"  # a file the agent shared with the owner (`share_file`): `shared`, its caption as `text`
    SWITCH = "switch"  # an in-place switch between agent runtimes, with collapsible handoff summary


class AgentSwitch(BaseModel):
    """Metadata for an in-place cross-agent switch divider item in a session's conversation."""

    from_runtime: str
    from_label: str
    to_runtime: str
    to_label: str
    mode: Literal["full", "delta", "none"]
    status: Literal["pending_wake", "syncing", "synced", "failed"]
    summary: str | None = None
    error: str | None = None
    handoff_file: str | None = None


class ItemStatus(StrEnum):
    RUNNING = "running"  # tool
    DONE = "done"  # tool, result
    ERROR = "error"  # tool, result
    PENDING = "pending"  # approval, question, next_step; prompt: sent, not taken in yet (held: Deliver)
    ALLOWED = "allowed"  # approval
    DENIED = "denied"  # approval
    ANSWERED = "answered"  # question; next_step: the owner wrote since
    DISMISSED = "dismissed"  # question
    CANCELLED = "cancelled"  # approval, question: withdrawn by the agent


class NextStepAction(BaseModel):
    label: str
    message: str = Field(description="sent as the owner's message when picked")


class MediaKind(StrEnum):
    IMAGE = "image"
    VIDEO = "video"


class MediaSource(StrEnum):
    FILE = "file"  # a file the conversation names: GET /v1/sessions/{id}/media?path=
    INLINE = "inline"  # an image inside a tool's result (no file): GET /v1/sessions/{id}/items/{seq}/media/{index}


class MediaRef(BaseModel):
    """An image or a video an item shows. The bytes are never in the conversation: each is fetched on its own."""

    source: MediaSource
    kind: MediaKind = Field(
        description="file: by its name (what it is, the content decides when served); inline: as the content says"
    )
    path: str | None = Field(
        default=None,
        description="file: as the conversation wrote it (absolute, ~/…, or relative to the session's folder); "
        "sent back as is",
    )
    inline_id: str | None = Field(
        default=None,
        description="When present, use the identified inline media route with this opaque ID, never the index alone.",
    )
    index: int | None = Field(default=None, description="inline: its place among the item's inline images, from 0")
    media_type: str | None = Field(default=None, description="inline: as the content says, e.g. image/png")


class TeamSenderKind(StrEnum):
    TEAMMATE = "teammate"  # a session's (or an agent's on a device token) send_task or send_message
    EVENT = "event"  # muxtower's own: a watched session's event, the concierge's
    TRIGGER = "trigger"  # a trigger's delivery


class TeamSender(BaseModel):
    """Who a prompt that is not the owner's own words is from: muxtower's own head on it (`teams/heads.py`),
    written by the daemon (from the sender's identity, the event, the trigger), never what the text says of
    itself."""

    via: Literal["task", "message"] = Field(
        description="send_task (a trigger's delivery too) or send_message (typed in at once: an event too)"
    )
    name: str = Field(
        description="the sending session's name, or the device an agent wrote with; an event: muxtower; a "
        "trigger: its name"
    )
    role: str | None = None
    session_id: str | None = Field(
        default=None, description="None: an agent on a device's token, an event or a trigger: not a session"
    )
    body_at: int = Field(description="where the words themselves start in the prompt's `text`, past the head")
    kind: TeamSenderKind = Field(
        default=TeamSenderKind.TEAMMATE,
        description="who it is: a teammate (session or device), muxtower's event, a trigger. Absent from a daemon "
        "before it: a teammate",
    )


class ConversationItem(BaseModel):
    """One normalized entry of a session's conversation. `seq` orders items; an item can be sent again
    with the same `seq` when its status changes (a tool finishing, a prompt being answered)."""

    seq: int
    at: datetime | None = None
    kind: ConversationItemKind
    text: str | None = None
    thinking: str | None = Field(
        default=None, description="the agent's reasoning or thought process for this step, collapsed by default"
    )
    tool_name: str | None = None
    description: str | None = Field(
        default=None, description="a tool call's own one-line account of itself, when the agent gave one"
    )
    status: ItemStatus | None = None
    ask: str | None = Field(default=None, description="next_step: the question its actions answer")
    actions: list[NextStepAction] = Field(
        default_factory=list, description="next_step: replies to pick, each sent as the owner's message"
    )
    images: list[str] = Field(
        default_factory=list,
        description="absolute paths of the images it shows, for GET /v1/sessions/{id}/image (older apps; `media` "
        "has them all)",
    )
    media: list[MediaRef] = Field(
        default_factory=list,
        description="the images and videos it shows: files it names (never a tool's input) and images inside a "
        "tool's result",
    )
    shared: SharedFile | None = Field(
        default=None, description="shared: the file, for GET /v1/sessions/{id}/shared/{file_id}"
    )
    team: TeamSender | None = Field(
        default=None,
        description="prompt: not the owner's own words (a teammate's task or message, muxtower's event, a "
        "trigger's delivery), who it is from (muxtower's own head on it); None: the owner's own (typed, or their "
        "Inbox handing an item over). The agent's items after it, until the next prompt, are that sender's turn",
    )
    switch: AgentSwitch | None = Field(
        default=None,
        description="switch: metadata about an in-place cross-agent switch and its context handoff status",
    )

    @model_validator(mode="after")
    def _team(self) -> "ConversationItem":
        if self.kind == ConversationItemKind.PROMPT and self.team is None and (head := read_head(self.text)):
            self.team = TeamSender(
                via=head.via,
                name=head.name,
                role=head.role,
                session_id=head.session_id,
                body_at=head.body_at,
                kind=TeamSenderKind(head.kind),
            )
        return self

    @model_validator(mode="after")
    def _images(self) -> "ConversationItem":
        if not self.images:
            self.images = shown_images(self.kind, self.tool_name, self.text)
        if not self.media:
            self.media = [
                MediaRef(source=MediaSource.FILE, kind=MediaKind.VIDEO if is_video(p) else MediaKind.IMAGE, path=p)
                for p in shown_media(self.kind, self.tool_name, self.text)
            ]
        return self


class Conversation(BaseModel):
    session_id: str
    items: list[ConversationItem]
    latest_seq: int
    thread: str | None = Field(
        default=None,
        description="which of the agent's conversations the items are of, where it starts new ones (Claude Code: on "
        "/clear, a new transcript): items of another one replace all shown (their seqs are their own, from its start)",
    )
    numbering: str | None = Field(
        default=None,
        description="which run of numbers the items' seqs are of, where one conversation can be numbered again (kept "
        "in memory and rebuilt after a restart, or a long transcript read from its end): a seq means another item "
        "under another numbering; null: its numbers never change",
    )


@dataclass(frozen=True)
class ConversationNews:
    """What the bus carries on `conversation:<session id>`, from every source: new or changed items, and the thread
    they are of (`Conversation.thread`; None where the source names none)."""

    items: list[ConversationItem]
    thread: str | None = None


class InterruptResult(BaseModel):
    session_id: str
    state: AgentState = Field(description="its state when asked: idle (nothing ran) is no error, nothing was sent")
