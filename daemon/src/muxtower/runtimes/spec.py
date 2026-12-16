"""Runtime definitions loaded from TOML: shipped defaults in runtimes/defaults/, overridden file-by-file
by $XDG_CONFIG_HOME/muxtower/runtimes/<name>.toml. A user file with the same name replaces the shipped
one entirely; a new file adds a runtime."""

import logging
import re
import time
import tomllib
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StrictBool, field_validator, model_validator

from muxtower.agents.logins.registry import LOGIN_ADAPTERS
from muxtower.matching import TIMED_OUT, Unfinished
from muxtower.runtimes.models import APPROVABLE_STATES, DIALOG, AgentState, Option, Queue
from muxtower.runtimes.patterns import DOTALL, MULTILINE, ScreenPattern

logger = logging.getLogger("muxtower.runtimes")


class Step(BaseModel):
    """One thing to send: literal text (may contain "{option}") or a tmux key name, optionally after `delay` s."""

    text: str | None = None
    key: str | None = None
    delay: float = Field(default=0.0, ge=0, le=2)


# Colours, and links (`capture-pane -e` writes each one's address), which tmux ends with ESC \\ and others with BEL.
ANSI = re.compile(r"\x1b\[[0-9;:?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_FRAME = "╌─━│┃╎┆┊"


def _text_of(block: str) -> list[str]:
    """A dialog's lines as text: stripped, blank ones and lines that only frame it (╌╌╌) dropped, a frame's
    left edge (│) taken off."""
    out = []
    for line in block.splitlines():
        text = line.strip()
        if text[:1] in ("│", "┃"):
            text = text[1:].strip()
        if text and text.strip(_FRAME):
            out.append(text)
    return out


def _anchored(pattern: str) -> str:
    """A pattern that opens with a lookahead is tried at every position of the screen, and each try scans
    to its end (screens are matched with DOTALL): quadratic, tens of milliseconds a pane a second."""
    if pattern.startswith("(?=") or pattern.startswith("(?!"):
        raise ValueError(f"pattern {pattern!r} opens with a lookahead: anchor it, \\A(?=…)")
    return pattern


class RuleConfig(BaseModel):
    name: str
    state: AgentState
    pattern: str
    # Search only the screen's last lines (blank ones below the last text not counted); 0: all of it. For a
    # sign that sits at the bottom, so the same words in the conversation above it do not count.
    last_lines: int = Field(default=0, ge=0)
    # Look only at what is above the input box (`RuntimeConfig.prompt`), while it shows: the end of the
    # conversation, for a sign that only counts as the last thing said (an error the agent ended on).
    above_prompt: bool = False
    takes_text: StrictBool = False
    login: StrictBool = False
    deliver_after: StrictBool = False
    # A question dialog the owner may skip by typing in the message box instead of picking an option:
    # sending text dismisses it (`deny` keys), waits for the prompt box, and sends the text (falling back
    # to held auto-delivery if the dialog is slow to close). Implies `deliver_after`.
    dismiss_on_input: StrictBool = False
    # This dialog replaces the normal input box, so it cannot be a panel above it.
    replaces_prompt: StrictBool = False
    # What kind of prompt it is, when the app shows it its own way (`peer_message`: a message from another
    # agent session, held for the owner to deliver or deny), and who it is from: group 1 of `sender`.
    kind: str | None = None
    sender: str | None = None
    # What it is about, for a rule that knows better than `[context] detail`: tried in their place, on the
    # same text (the dialog from its top line). A dialog the rules do not know by name says its title.
    detail: list[str] | None = None

    @model_validator(mode="after")
    def dialog_flags(self) -> "RuleConfig":
        if (
            self.takes_text or self.login or self.replaces_prompt or self.deliver_after or self.dismiss_on_input
        ) and self.state not in APPROVABLE_STATES:
            raise ValueError("dialog flags require a dialog state")
        if (self.deliver_after or self.dismiss_on_input) and (self.takes_text or self.login):
            raise ValueError("text and login dialogs cannot deliver held input")
        return self

    @field_validator("pattern")
    @classmethod
    def anchored_lookahead(cls, pattern: str) -> str:
        return _anchored(pattern)

    @field_validator("detail")
    @classmethod
    def anchored_detail(cls, patterns: list[str] | None) -> list[str] | None:
        return [_anchored(p) for p in patterns] if patterns is not None else None


class MenuConfig(BaseModel):
    """How a dialog's choices look: one line starts with the cursor glyph, the other choices sit in the
    same column right above/below it, optionally numbered ("1. Yes")."""

    cursor: str = "❯"
    # Other glyphs a dialog of its marks the highlighted choice with, tried when none shows `cursor` (Codex's
    # first-start sign-in uses ">").
    other_cursors: list[str] = Field(default_factory=list)
    search_last_lines: int = 40


class ApproveConfig(BaseModel):
    # Per state: label patterns tried in order; the first matching option is chosen. An empty list means
    # "never pick for me": approving that state needs an explicit option.
    prefer: dict[AgentState, list[str]] = Field(default_factory=dict)
    # Fallback for every state when no preferred label is on screen.
    default: list[str] = Field(default_factory=lambda: [r"^Yes\b"])
    up_key: str = "Up"
    down_key: str = "Down"
    confirm_key: str = "Enter"
    # Key that toggles a multi-select option when it differs from `confirm_key` (e.g. "Space" in TUIs where
    # `confirm_key` submits the question immediately without a separate Next/Submit row). None: `confirm_key` toggles.
    toggle_key: str | None = None


class DenyConfig(BaseModel):
    send: list[Step] = Field(default_factory=lambda: [Step(key="Escape")])


class SuggestionConfig(BaseModel):
    """The prompt an agent suggests in its empty input line after a turn (Claude Code draws it faint), and
    the keys that take and send it. Read from the input box's line (`prompt_line`, group 1, on the plain
    screen), and believed only when that line is drawn in `style` (on the screen with its colours): text
    typed there is not."""

    prompt_line: str
    style: str
    accept: list[Step] = Field(default_factory=lambda: [Step(key="Right"), Step(key="Enter")])


class SendQueuedConfig(BaseModel):
    """Messages typed while the agent works wait in its queue; the keys that make it take them in at once, for
    an agent that has such keys. `shown` says a message waits: searched in what is above the input box, its
    last `last_lines` (blank lines dropped). `box_empty` matches the input box only while nothing is typed
    in it: the keys send a half-written draft too."""

    shown: str
    box_empty: str
    keys: list[Step]
    last_lines: int = Field(default=30, ge=1)

    @field_validator("shown", "box_empty")
    @classmethod
    def anchored_patterns(cls, pattern: str) -> str:
        return _anchored(pattern)


class BusyInputConfig(BaseModel):
    """How a message is submitted while the agent works (`busy`), in place of plain Enter. `steer` sends it
    into the running turn; `queue` queues it for after the current step. An empty list falls back to Enter."""

    steer: list[Step] = Field(default_factory=list)
    queue: list[Step] = Field(default_factory=list)


class BackgroundTasksConfig(BaseModel):
    """Running background tasks, timers, shells, or subagents shown in the terminal's status area, surfaced in
    the conversation view so the reader can see what is still running without switching to the terminal.
    Each pattern in `lines` is searched across each line of the bottom status window (its group 1 becomes one
    displayed entry); if none matches, `fallback` patterns are tried (e.g. a narrow footer count)."""

    lines: list[str] = Field(default_factory=list)
    fallback: list[str] = Field(default_factory=list)
    last_lines: int = Field(default=10, ge=1)
    above_prompt_lines: int = Field(default=0, ge=0)
    require_prompt: bool = False
    max_items: int = Field(default=8, ge=1, le=20)
    # When true, visible background tasks keep an otherwise-idle session in BUSY even after a Stop hook
    # (for runtimes like Claude Code and Codex whose Stop hook does not report whether background work remains).
    keeps_busy: StrictBool = False
    # Patterns matched against extracted `background_tasks` entries that always represent active non-daemon work
    # (for runtimes where `keeps_busy` is false because daemon tasks also appear in the tray).
    keeps_busy_patterns: list[str] = Field(default_factory=list)

    @field_validator("lines", "fallback", "keeps_busy_patterns")
    @classmethod
    def anchored_task_patterns(cls, patterns: list[str]) -> list[str]:
        return [_anchored(p) for p in patterns]


class SubmitConfig(BaseModel):
    """How to tell that a message typed into the input box was sent (`terminal/submit.py`). Characters that reach
    the agent in one read with the Enter behind them can be taken for a paste, the Enter for a new line in it
    (Claude Code past about 64 characters, CJK or not): the message then sits in the box, unsent. Proof that it
    went: one of `hook_events` after it was typed, or the box no longer holding it. Without proof after
    `retry_after` seconds, while the box holds exactly what was typed (whitespace aside: the box wraps), the
    `retry_key` is pressed once; still there `give_up_after` seconds later, the session says "typed but not sent"
    (`Session.unsent`). A box holding anything else is never touched.

    What it cannot tell: a long or multi-line message is pasted, and a box that shows it as "[Pasted text #n]"
    (Claude Code), not as its text, never holds it exactly, so no Enter is pressed for it again (the paste's own
    pause before its Enter stays); and a hook counts whatever prompt it is for, so a UserPromptSubmit from an
    earlier queued message, taken in meanwhile, counts as proof too."""

    # The input box at the bottom of the screen, group 1 what is typed in it (searched in the last `last_lines`).
    box: str
    last_lines: int = Field(default=40, ge=4)
    # A picture pasted in shows in the box as this (Claude Code: "[Image #2]"); without it a message with
    # pictures is not checked.
    image: str | None = None
    # The box's first line, with its colours, while it shows a placeholder or a suggestion (drawn faint), not
    # typed text. A message is typed only into an empty box: one holding text (a draft, an unsent message)
    # refuses it (409), as what is typed would join it. Without it, any text there counts as typed.
    placeholder: str | None = None
    hook_events: list[str] = Field(default_factory=list)
    retry_key: str = "Enter"
    retry_after: float = Field(default=1.5, ge=0.2, le=10)
    give_up_after: float = Field(default=2.0, ge=0.2, le=10)

    @field_validator("box", "image", "placeholder")
    @classmethod
    def anchored_patterns(cls, pattern: str | None) -> str | None:
        return _anchored(pattern) if pattern else pattern


class ContextConfig(BaseModel):
    """What a dialog asks about, read off the screen for whoever approves it elsewhere (`pending.tool_name`
    and `pending.detail`, when no hook said). Searched only where the dialog is (`Runtime.dialog_lines`),
    its last `last_lines`, from its top line on: the words of an older call or a quoted dialog in the
    conversation are not it."""

    # The dialog's first line (a rule above it); the last such line counts. Without one, or when none shows,
    # the details are searched in all of the dialog's lines and no tool is read.
    top: str | None = None
    # Group 1 is the tool: the first line matching it going up from the top line (the call the dialog is
    # about), within `tool_lines`, and before an earlier top line or a `tool_stop` line (another item of
    # the conversation) that it does not match.
    tool: str | None = None
    tool_stop: str | None = None
    tool_lines: int = Field(default=8, ge=1)
    # Tried in order on the dialog from its top line, the first match's group 1 is the detail: its lines
    # stripped, blank ones dropped, cut to `detail_chars`.
    detail: list[str] = Field(default_factory=list)
    detail_chars: int = Field(default=500, ge=20, le=4000)
    last_lines: int = Field(default=40, ge=1)

    @field_validator("top", "tool", "tool_stop")
    @classmethod
    def anchored_tool(cls, pattern: str | None) -> str | None:
        return _anchored(pattern) if pattern else pattern

    @field_validator("detail")
    @classmethod
    def anchored_detail(cls, patterns: list[str]) -> list[str]:
        return [_anchored(p) for p in patterns]


class PermissionMode(BaseModel):
    """A way to start the agent with more or less asked of the owner: what it adds to the command line."""

    id: str
    label: str
    args: list[str]
    dangerous: bool = False  # nothing asked, or nothing sandboxed: warned about, never an agent's to pick
    usual: bool = False  # what the agent does when its own settings say nothing (its place in the order)


class SideChatConfig(BaseModel):
    """How this runtime answers an out-of-band, read-only side question without touching the live session
    (`side_chat/`): argv after `binary`, optional `fork_args` used when the session's native conversation ID
    (`{agent_id}`) is known so the CLI can ephemerally fork its full context, how the prompt is passed
    (`stdin`, `stdin_combined`, or `{prompt}` in `args`), and how the reply is read (`stdout` or
    `{output_file}`). Runs in the session's working directory when available (read-only tools and web search),
    falling back to an empty temp directory."""

    args: list[str]
    fork_args: list[str] | None = None
    input: Literal["stdin", "stdin_combined", "arg"] = "stdin"
    fork_input: Literal["stdin", "stdin_combined", "arg"] | None = None
    output: Literal["stdout", "file"] = "stdout"
    timeout_seconds: float = Field(default=120.0, ge=5.0, le=600.0)


@dataclass(frozen=True)
class Shipped:
    """Marks a RuntimeConfig field that an override file leaving it out takes from the shipped file of the
    same name. Owners override a runtime by copying its shipped file, so a copy made before a field was
    added lacks it; these say what the agent and its CLI are and do (accounts, options, how it takes
    input), which a copy is not meant to change by leaving them out. What reads the screen (rules, prompt,
    menu, approve, …) is the copy's own: never mixed with the shipped one."""


SHIPPED = Shipped()


class RuntimeConfig(BaseModel):
    name: str
    binary: str
    hooks: str | None = None  # name of a hook integration, e.g. "claude-code"
    account_home_env: Annotated[str | None, SHIPPED] = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    account_default_folder: Annotated[str | None, SHIPPED] = None
    auth_overrides: Annotated[list[str], SHIPPED] = Field(default_factory=list)
    login_command: Annotated[str | None, SHIPPED] = None
    login_check: Annotated[str | None, SHIPPED] = None
    # The subscription its logins are signed into, whose usage is read (`subscriptions/`: "claude", "codex");
    # None: no plan. An unknown one turns off that runtime's plan usage, logged (`subscriptions/wiring.py`).
    plan: Annotated[str | None, SHIPPED] = None

    @field_validator(
        "rename_command",
        "login_command",
        "login_check",
        "account_home_env",
        "account_default_folder",
        "plan",
        mode="before",
    )
    @classmethod
    def empty_is_off(cls, value: object) -> object:
        """TOML has no null: "" turns off an inherited text field (`Shipped`) in an override copy."""
        return None if value == "" else value

    @model_validator(mode="after")
    def account_support(self) -> "RuntimeConfig":
        if any(
            (
                self.account_home_env,
                self.account_default_folder,
                self.auth_overrides,
                self.login_command,
                self.login_check,
            )
        ):
            if (
                not self.account_home_env
                or not self.account_default_folder
                or not self.login_command
                or self.login_check not in LOGIN_ADAPTERS
            ):
                raise ValueError(
                    "account support requires a home variable, default folder, login command and known login check"
                )
            if Path(self.account_default_folder).is_absolute() or ".." in Path(self.account_default_folder).parts:
                raise ValueError("account_default_folder must be relative to the user's home")
            if any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) for name in self.auth_overrides):
                raise ValueError("auth_overrides must contain environment variable names")
        return self

    default_state: AgentState = AgentState.UNKNOWN
    auto_approve_states: list[AgentState] = Field(default_factory=list)
    # Seconds between typed text and the Enter that sends it. A TUI that takes quickly typed characters
    # for a paste (Codex) turns an Enter right behind them into a new line instead of sending.
    enter_delay: Annotated[float, SHIPPED] = Field(default=0.0, ge=0, le=2)
    # How to tell that a typed message was sent, and send it again with one more Enter when it was not
    # (`SubmitConfig`). None: nothing is checked (as before 0.1.273).
    submit: Annotated[SubmitConfig | None, SHIPPED] = None
    # A hook that says "working" is believed until the screen has shown no sign of work, and its input box
    # (`prompt`, where it names one), for this many seconds (0: always). For an agent whose hooks do not report
    # every way a turn ends (Codex has no failure event; Claude Code's Stop does not come after an interrupt).
    busy_stale_seconds: Annotated[float, SHIPPED] = Field(default=0.0, ge=0)
    # The same while the box does not show (a view of its own that may hide work, a layout `prompt` misses, the
    # agent gone to a shell): longer, so a stuck "working" ends all the same. Unset: busy_stale_seconds.
    busy_stale_hidden_seconds: Annotated[float | None, SHIPPED] = Field(default=None, ge=0)

    @property
    def busy_stale_hidden(self) -> float:
        hidden = self.busy_stale_hidden_seconds
        return self.busy_stale_seconds if hidden is None else hidden

    # A message sent while one of its dialogs shows waits until it closes (typed in, it would answer it).
    hold_dialog_input: Annotated[StrictBool, SHIPPED] = True
    # Its own command that retitles the conversation (Claude Code: `/rename <name>`): typed in, idle, when
    # the owner renames a session in muxtower (`sessions/titles.py`). None: it has no such command.
    rename_command: Annotated[str | None, SHIPPED] = None
    # Its prompt runs a line that starts with `!` as a shell command (Claude Code): the app offers to put code in so.
    bang_commands: Annotated[StrictBool, SHIPPED] = False
    # ← at its empty prompt moves the conversation to the background (Claude Code 2.1.322+): the app asks first.
    left_backgrounds: Annotated[StrictBool, SHIPPED] = False
    # A pane of it also linked to a thread (`Session.remote_id`) is a thread of the agent's own shared server
    # (Codex): messages go to that thread whole, and archiving closes only the pane. Otherwise the link is
    # Remote Control, which would hand an owner's message over as another session's: the pane is typed into.
    linked_thread: Annotated[StrictBool, SHIPPED] = False
    # Where its conversation went on is looked up from its transcripts (Claude Code moves to a new file on
    # /clear, /compact or a resume), and the lookups kept (`recovery/resumable.py`).
    lookup_continued_transcript: Annotated[StrictBool, SHIPPED] = False
    rules: list[RuleConfig] = Field(default_factory=list)
    # Starting it again after its machine restarted (`sessions/interrupted.py`): what resumes a conversation
    # (followed by its id), what passes an initial interactive prompt (default `--` before positional text;
    # Antigravity takes `-i`), and which options take a value, to tell them from a first prompt (never resent).
    resume: Annotated[list[str], SHIPPED] = Field(default_factory=list)
    prompt_args: Annotated[list[str], SHIPPED] = Field(default_factory=lambda: ["--"])
    option_values: Annotated[list[str], SHIPPED] = Field(default_factory=list)
    # The name muxtower gives a session, handed to the agent as it starts ("{name}" in them), so its own
    # title (Claude Code's prompt box, claude.ai's Remote Control list) says the same; not when the
    # arguments already give one (`name_options`).
    name_args: Annotated[list[str], SHIPPED] = Field(default_factory=list)
    name_options: Annotated[list[str], SHIPPED] = Field(default_factory=list)
    # The agent's input box, as it shows at the bottom (a match starts at its first line). A dialog either
    # takes its place, or (`panel_rule`) sits right above it, framed by rule lines. While the box shows,
    # rules for a dialog see only that framed panel, or nothing: the words a dialog uses, quoted in a reply
    # or a diff above the box, do not make one.
    prompt: str | None = None
    prompt_last_lines: int = Field(default=12, ge=1)
    panel_rule: str | None = None  # a line that frames the box and a panel above it, e.g. '^─{8,}\s*$'
    panel_lines: int = Field(default=25, ge=1)  # the tallest such panel
    menu: MenuConfig = Field(default_factory=MenuConfig)
    context: ContextConfig = Field(default_factory=ContextConfig)
    suggestion: SuggestionConfig | None = None
    send_queued: SendQueuedConfig | None = None
    busy_input: Annotated[BusyInputConfig | None, SHIPPED] = None
    background_tasks: BackgroundTasksConfig | None = None
    approve: ApproveConfig = Field(default_factory=ApproveConfig)
    deny: DenyConfig = Field(default_factory=DenyConfig)
    # Out-of-band side chat CLI configuration (`side_chat/`), inherited by user overrides unless set.
    side_chat: Annotated[SideChatConfig | None, SHIPPED] = None
    # The permission modes it can be started in, least to most permissive (`sessions/launch.py`).
    permission_modes: list[PermissionMode] = Field(default_factory=list)


@dataclass
class Menu:
    options: list[Option]
    cursor: int  # index of the highlighted option


@dataclass
class Classification:
    state: AgentState
    rule: str | None  # name of the matching rule, None when default_state applied
    menu: Menu | None = None
    # The rule that took longest to try, and its seconds: what shows a rule gone slow (`usage/`).
    slowest: tuple[str, float] | None = field(default=None, compare=False)
    # What a dialog asks about, read off it (`ContextConfig`): set only when a dialog's rule matched.
    tool_name: str | None = None
    detail: str | None = None
    kind: str | None = None  # the rule's `kind`
    sender: str | None = None
    takes_text: bool = False
    login: bool = False
    deliver_after: bool = False
    dismiss_on_input: bool = False
    # The runtime names an input box (`prompt`) and it does not show at the bottom: the agent may be in a view of
    # its own (Claude Code's transcript, ctrl+o) that hides its work, so an idle screen is no sign it stopped.
    box_missing: bool = False

    @property
    def options(self) -> list[Option]:
        return self.menu.options if self.menu else []


_NUMBERED = re.compile(r"^(\d+)\.\s+(.*)$")
_CHOICE_OPENER = re.compile(
    r"^(?:\[.\]|[◯◉☐☒☑✔⚠▸]|(?:Yes|No|Allow|Deny|Accept|Reject|Approve|Cancel|Continue|Skip|Run|Use|Deliver|Keep|Switch)\b)"
)


def _is_wide(ch: str) -> bool:
    return unicodedata.east_asian_width(ch) in ("W", "F")


def _display_width(text: str) -> int:
    return sum(2 if _is_wide(ch) else 1 for ch in text)


_BOX_TOP = re.compile(r"(?:^|(?<!\s)\s{2,})[┌╭]─")
_BOX_BOTTOM = re.compile(r"(?:^|(?<!\s)\s{2,})[└╰]─")
_BOX_EDGE = re.compile(r"(?:^|(?<!\s)\s{2,})[┌╭│└╰├]")
_NOTES = re.compile(r"^\s*Notes: press n to add notes\s*$")  # under a menu with previews: no choice


def left_of_preview(lines: list[str]) -> list[str]:
    """The lines without a preview box drawn to the right of a menu: Claude Code shows the focused option's
    mockup (AskUserQuestion's `preview`) in a frame beside its list, from the list's first line to the
    frame's bottom. Each line in that span keeps only what is left of the frame's edge; the "Notes" line
    under such a menu goes too."""
    out = list(lines)
    i = 0
    while i < len(out):
        top = _BOX_TOP.search(out[i])
        if top is None or len(out[i][: top.end()].rstrip("─")) < 8:  # a frame at the left edge: no side box
            i += 1
            continue
        bottom = next((j for j in range(i + 1, len(out)) if _BOX_BOTTOM.search(out[j])), None)
        if bottom is None:
            break
        span = range(i, bottom + 1)
        if not any((e := _BOX_EDGE.search(out[j])) and out[j][: e.start()].strip() for j in span):
            i = bottom + 1  # nothing beside it: a frame of its own, not a preview
            continue
        for j in span:
            edge = _BOX_EDGE.search(out[j])
            if edge is not None:
                out[j] = out[j][: edge.start()].rstrip()
        i = bottom + 1
    return [line for line in out if not _NOTES.match(line)]


CHOSEN = "✔"  # marks the choice in effect (Claude Code's theme), next to the cursor or on its own


class Runtime:
    """A runtime with its screen rules compiled."""

    def __init__(self, config: RuntimeConfig, source: str) -> None:
        self.config = config
        self.source = source

        def one(field: str, pattern: str, flags: int = 0) -> ScreenPattern:
            return ScreenPattern(f"{config.name}: {field}", pattern, flags)

        def maybe(field: str, pattern: str | None, flags: int = 0) -> ScreenPattern | None:
            return one(field, pattern, flags) if pattern else None

        def each(field: str, patterns: list[str]) -> list[ScreenPattern]:
            return [one(f"{field}[{i}]", p) for i, p in enumerate(patterns)]

        self.rules = [(r, one(f"rule {r.name}", r.pattern, DOTALL)) for r in config.rules]
        self.senders = {r.name: one(f"rule {r.name} sender", r.sender, MULTILINE) for r in config.rules if r.sender}
        self.details = {r.name: each(f"rule {r.name} detail", r.detail) for r in config.rules if r.detail is not None}
        self.deliver_after = frozenset(r.name for r, _ in self.rules if r.deliver_after or r.dismiss_on_input)
        self.dismiss_on_input = frozenset(r.name for r, _ in self.rules if r.dismiss_on_input)
        self.prompt = maybe("prompt", config.prompt, MULTILINE)
        self.has_dialogs = self.prompt is not None or any(r.state in APPROVABLE_STATES for r, _ in self.rules)
        self.panel_rule = maybe("panel_rule", config.panel_rule)
        self.prefer = {state: each(f"approve.prefer.{state}", ps) for state, ps in config.approve.prefer.items()}
        self.default = each("approve.default", config.approve.default)
        said = config.suggestion
        self.suggestion_line = one("suggestion.prompt_line", said.prompt_line) if said else None
        self.suggestion_style = one("suggestion.style", said.style) if said else None
        queued = config.send_queued
        self.queued_shown = one("send_queued.shown", queued.shown) if queued else None
        self.queued_box_empty = one("send_queued.box_empty", queued.box_empty) if queued else None
        bg = config.background_tasks
        self.background_task_lines = each("background_tasks.lines", bg.lines) if bg else []
        self.background_task_fallback = each("background_tasks.fallback", bg.fallback) if bg else []
        self.background_task_keeps_busy = (
            each("background_tasks.keeps_busy_patterns", bg.keeps_busy_patterns) if bg else []
        )
        submit = config.submit
        self.submit_box = one("submit.box", submit.box, MULTILINE) if submit else None
        self.submit_image = maybe("submit.image", submit.image) if submit else None
        self.submit_placeholder = maybe("submit.placeholder", submit.placeholder) if submit else None
        context = config.context
        self.context_top = maybe("context.top", context.top)
        self.context_tool = maybe("context.tool", context.tool)
        self.context_stop = maybe("context.tool_stop", context.tool_stop)
        self.context_detail = each("context.detail", context.detail)

    @property
    def name(self) -> str:
        return self.config.name

    def box_at(self, lines: list[str]) -> int | None | Unfinished:
        """The line the input box starts on, while it shows at the bottom; TIMED_OUT when that is not known."""
        shown = max(len(lines) - self.config.prompt_last_lines, 0)
        found = self.prompt.search("\n".join(lines[shown:])) if self.prompt else None
        if found is None or found is TIMED_OUT:
            return found
        return shown + found.string.count("\n", 0, found.start())

    def dialog_lines(self, lines: list[str], box: int | None | Unfinished) -> list[str] | None:
        """Where a dialog can be: the whole screen while no input box shows at the bottom; else only the panel
        framed right above the box (`panel_rule`), or nowhere (None). Nowhere too while it is not known
        whether the box shows: the words of a dialog quoted above it would be taken for one."""
        if box is TIMED_OUT:
            return None
        top = self._panel_top(lines, box)
        return lines if box is None else lines[top + 1 : box] if top is not None else None

    def _panel_top(self, lines: list[str], box: int | None | Unfinished) -> int | None:
        """The rule line that frames the panel right above the input box, while the box shows."""
        if not isinstance(box, int) or self.panel_rule is None:
            return None
        rule = self.panel_rule
        return next(
            (i for i in range(box - 1, max(box - self.config.panel_lines, 0) - 1, -1) if rule.match(lines[i])), None
        )

    def classify(self, screen: str) -> Classification:
        lines = screen.rstrip().splitlines()
        box = self.box_at(lines)
        dialog = self.dialog_lines(lines, box)
        above = lines[:box] if isinstance(box, int) else lines
        missing = self.prompt is not None and not isinstance(box, int)
        slowest: tuple[str, float] | None = None
        for rule, pattern in self.rules:
            if rule.replaces_prompt and box is not None:
                continue
            seen = dialog if rule.state in APPROVABLE_STATES else above if rule.above_prompt else lines
            if seen is None:
                continue
            started = time.perf_counter()
            found = pattern.search("\n".join(seen[-rule.last_lines :]) if rule.last_lines else "\n".join(seen))
            took = time.perf_counter() - started
            if slowest is None or took > slowest[1]:
                slowest = (rule.name, took)
            if found:
                if rule.state in APPROVABLE_STATES and dialog is not None:
                    menu = self._parse_menu_lines(dialog) if not rule.takes_text else None
                    if rule.takes_text or rule.login:
                        # A text field can echo credentials. Its contents are never dialog detail.
                        return Classification(
                            rule.state,
                            rule.name,
                            menu,
                            slowest,
                            kind=rule.kind or (DIALOG if rule.takes_text else None),
                            takes_text=rule.takes_text,
                            login=rule.login,
                        )
                    # A panel is read with the rule that frames it, as a dialog that took the whole screen is.
                    top = self._panel_top(lines, box)
                    framed = lines[top:box] if top is not None and isinstance(box, int) else dialog
                    tool, detail = self.context_of(framed, self.details.get(rule.name))
                    sender = None
                    if (said := self.senders.get(rule.name)) and (who := said.search("\n".join(dialog))):
                        sender = who.group(1).strip() or None
                    return Classification(
                        rule.state,
                        rule.name,
                        menu,
                        slowest,
                        tool,
                        detail,
                        rule.kind,
                        sender,
                        deliver_after=rule.deliver_after or rule.dismiss_on_input,
                        dismiss_on_input=rule.dismiss_on_input,
                        box_missing=missing,
                    )
                return Classification(rule.state, rule.name, None, slowest, box_missing=missing)
        return Classification(self.config.default_state, None, None, slowest, box_missing=missing)

    def suggestion_line_of(self, screen: str) -> str | None:
        """The text in the input box's line, when it could be a suggestion (to be checked in colour, by
        `suggestion_of`): only while the box shows at the bottom."""
        if self.suggestion_line is None:
            return None
        lines = screen.rstrip().splitlines()
        box = self.box_at(lines)
        if not isinstance(box, int):
            return None
        for line in lines[box : box + self.config.prompt_last_lines]:
            if found := self.suggestion_line.match(line):
                return found.group(1).strip() or None
        return None

    def suggestion_of(self, ansi: str) -> str | None:
        """The suggestion on a screen with its colours: the input line's text, drawn in its style."""
        if self.suggestion_line is None or self.suggestion_style is None:
            return None
        plain_lines = [ANSI.sub("", line) for line in ansi.rstrip().splitlines()]
        box = self.box_at(plain_lines)
        if not isinstance(box, int):
            return None
        raw = ansi.rstrip().splitlines()
        for i in range(box, min(len(raw), box + self.config.prompt_last_lines)):
            if (found := self.suggestion_line.match(plain_lines[i])) and self.suggestion_style.search(raw[i]):
                return found.group(1).strip() or None
        return None

    def queue_of(self, screen: str) -> Queue:
        """Whether a message waits in the agent's queue, and whether it can be sent in now (`SendQueuedConfig`)."""
        said = self.config.send_queued
        if said is None or self.queued_shown is None or self.queued_box_empty is None:
            return Queue.NONE
        lines = screen.rstrip().splitlines()
        box = self.box_at(lines)
        if not isinstance(box, int):
            return Queue.NONE
        above = [line for line in lines[:box] if line.strip()][-said.last_lines :]
        if not self.queued_shown.search("\n".join(above)):
            return Queue.NONE
        return Queue.READY if self.queued_box_empty.match("\n".join(lines[box:])) else Queue.DRAFT

    def _status_window(self, lines: list[str], box: int | None | Unfinished, cfg: BackgroundTasksConfig) -> list[str]:
        """Lines around the bottom status area (excluding the user's input box itself) for background tasks."""
        if box is TIMED_OUT:
            return []
        if isinstance(box, int):
            above = lines[max(0, box - cfg.above_prompt_lines) : box] if cfg.above_prompt_lines else []
            # If the prompt box is framed by horizontal rules (`─{8,}`), start below its closing rule; else
            # skip only the prompt cursor line itself (e.g. Codex's `› ` composer line).
            if len(lines[box]) >= 8 and set(lines[box].strip()) <= {"─", "━", "╌"}:
                close = next(
                    (
                        i
                        for i in range(box + 1, len(lines))
                        if len(lines[i].strip()) >= 8 and set(lines[i].strip()) <= {"─", "━", "╌"}
                    ),
                    box,
                )
                below = lines[close + 1 :]
            else:
                below = lines[box + 1 :]
            return [*above, *below]
        return [] if cfg.require_prompt else lines[-cfg.last_lines :]

    def background_tasks_of(self, screen: str) -> list[str]:
        """Running background tasks, timers, shells, or subagents currently visible in the terminal status area."""
        cfg = self.config.background_tasks
        if cfg is None or (not self.background_task_lines and not self.background_task_fallback):
            return []
        lines = screen.rstrip().splitlines()
        window = self._status_window(lines, self.box_at(lines), cfg)
        if not window:
            return []

        def collect(patterns: list[ScreenPattern]) -> list[str]:
            found_items: list[str] = []
            seen: set[str] = set()
            for line in window:
                for pat in patterns:
                    pos = 0
                    while pos < len(line):
                        matched = pat.search(line[pos:])
                        if not matched:
                            break
                        raw = (matched.group(1) if matched.lastindex else matched.group(0)) or ""
                        text = " ".join(raw.split())
                        if text and text not in seen:
                            seen.add(text)
                            found_items.append(text)
                            if len(found_items) >= cfg.max_items:
                                return found_items
                        pos += max(matched.end(), 1)
            return found_items

        items = collect(self.background_task_lines)
        if not items and self.background_task_fallback:
            items = collect(self.background_task_fallback)
        return items

    def background_tasks_keep_busy(self, tasks: list[str]) -> bool:
        """Whether any extracted background task entry keeps an otherwise-idle session BUSY."""
        cfg = self.config.background_tasks
        if cfg is None or not tasks:
            return False
        if cfg.keeps_busy:
            return True
        return any(pat.search(task) for task in tasks for pat in self.background_task_keeps_busy)

    def _typed_match(self, lines: list[str]) -> tuple[str, int] | None:
        """What is typed in the input box (`SubmitConfig.box`, group 1) and the index of its first line in `lines`;
        None when the box does not show, or that is not known."""
        if self.config.submit is None or self.submit_box is None:
            return None
        tail = lines[-self.config.submit.last_lines :]
        found = self.submit_box.search("\n".join(tail))
        if found is None or found is TIMED_OUT:
            return None
        offset = len(lines) - len(tail)
        pos = found.start(1) if found.start(1) >= 0 else found.start(0)
        at = offset + found.string.count("\n", 0, pos)
        return found.group(1) or "", at

    def typed_in(self, screen: str) -> str | None:
        """What is typed in the input box at the bottom (`SubmitConfig.box`, group 1); None when the box does not
        show, or that is not known."""
        matched = self._typed_match(screen.rstrip().splitlines())
        return None if matched is None else matched[0]

    def typed_text(self, ansi: str) -> str | None:
        """What is typed in the input box, read on a capture with colours: "" when it holds nothing, or only a
        placeholder or a suggestion (`SubmitConfig.placeholder`); None when no box shows."""
        raw = ansi.rstrip().splitlines()
        plain = [ANSI.sub("", line) for line in raw]
        matched = self._typed_match(plain)
        if matched is None:
            return None
        typed, at = matched
        if not typed.strip():
            return ""
        if self.submit_placeholder is not None and self.submit_placeholder.search(raw[at]):
            return ""
        return typed

    def context_of(
        self, dialog: list[str], details: list[ScreenPattern] | None = None
    ) -> tuple[str | None, str | None]:
        """The tool a dialog is about and what it would do, from the dialog's own lines (`ContextConfig`), its
        detail by `details` when its rule has its own."""
        context = self.config.context
        lines = dialog[-context.last_lines :]
        top = None
        if self.context_top:
            top = next((i for i in range(len(lines) - 1, -1, -1) if self.context_top.match(lines[i])), None)
        tool = None
        if top is not None and self.context_tool:
            for line in reversed(lines[max(top - context.tool_lines, 0) : top]):
                if found := self.context_tool.match(line):
                    tool = found.group(1).strip() or None
                    break
                if (self.context_top and self.context_top.match(line)) or (
                    self.context_stop and self.context_stop.match(line)
                ):
                    break
        text = "\n".join(lines[top or 0 :])
        for pattern in self.context_detail if details is None else details:
            found = pattern.search(text)
            detail = "\n".join(_text_of(found.group(1) or "")) if found else ""
            if detail:
                cut = (
                    detail if len(detail) <= context.detail_chars else detail[: context.detail_chars - 1].rstrip() + "…"
                )
                return tool, cut
        return tool, None

    def parse_menu(self, screen: str) -> Menu | None:
        """The lowest block of 2+ choices around a cursor line in the dialog area. A lone cursor line or
        multi-line input box is not a menu."""
        lines = screen.rstrip().splitlines()
        dialog = self.dialog_lines(lines, self.box_at(lines))
        return self._parse_menu_lines(dialog) if dialog is not None else None

    def _parse_menu_lines(self, dialog: list[str]) -> Menu | None:
        lines = left_of_preview(dialog[-self.config.menu.search_last_lines :])
        for cursor in (self.config.menu.cursor, *self.config.menu.other_cursors):
            for at in range(len(lines) - 1, -1, -1):
                if lines[at].lstrip().startswith(cursor):
                    menu = self._menu_at(lines, at, cursor)
                    if menu is not None and len(menu.options) >= 2:
                        return menu
        return None

    def _menu_at(self, lines: list[str], at: int, cursor: str) -> Menu | None:
        cursor_line = lines[at]
        if not cursor_line.lstrip()[len(cursor) :].strip():
            return None
        column = len(cursor_line) - len(cursor_line.lstrip()) + len(cursor)
        column += len(cursor_line[column:]) - len(cursor_line[column:].lstrip())  # text start
        if cursor_line[column:].startswith(CHOSEN):  # "❯ ✔ Dark mode": the others line up with "Dark"
            rest = cursor_line[column + len(CHOSEN) :]
            column += len(CHOSEN) + len(rest) - len(rest.lstrip())

        numbered_menu = bool(_NUMBERED.match(cursor_line.lstrip()[len(cursor) :].strip()))
        cursors = (self.config.menu.cursor, *self.config.menu.other_cursors)
        screen_width = max((_display_width(line.rstrip()) for line in lines), default=0)

        def base_kind(line: str) -> str | None:
            """ "choice" (text starts exactly at `column`), "more" (a wrapped label or a choice's description,
            indented deeper), "gap" (a blank line between numbered choices, as Codex spaces them)."""
            head, body = line[:column], line[column:]
            if not line.strip():
                return "gap" if numbered_menu else None
            if not body.strip() or head.replace(cursor, "").replace(CHOSEN, "").strip():
                return None
            if body[:1].isspace():
                return "more"
            # Among numbered choices a line without a number is not one: Codex asks "Implement this plan?"
            # on the line right above its choices, in the same column.
            return "choice" if not numbered_menu or _NUMBERED.match(body.strip()) else None

        def wrap_candidate(line: str) -> bool:
            """A line soft-wrapped by the terminal to the left of `column` inside a numbered menu (e.g. a long CJK
            or prose option wrapped to column 0, or starting with a wrapped space before `column`)."""
            stripped = line.strip()
            return (
                numbered_menu
                and bool(stripped)
                and len(line) - len(line.lstrip()) < column
                and bool(stripped.strip(_FRAME))
                and not any(stripped.startswith(c) for c in cursors)
                and not _NUMBERED.match(stripped)
            )

        def kind_at(idx: int) -> str | None:
            k = base_kind(lines[idx])
            if k is not None or not wrap_candidate(lines[idx]):
                return k
            # Must follow a numbered choice (or indented description) without an intervening blank line.
            up = idx - 1
            while up >= 0 and base_kind(lines[up]) is None and wrap_candidate(lines[up]):
                up -= 1
            if up < 0 or base_kind(lines[up]) not in ("choice", "more"):
                return None
            # Either bounded below by another numbered choice, or genuinely wrapped off a full-width line.
            down = idx + 1
            while down < len(lines) and base_kind(lines[down]) is None and wrap_candidate(lines[down]):
                down += 1
            if down < len(lines) and base_kind(lines[down]) == "choice":
                return "wrap"
            prev_w = _display_width(lines[idx - 1].rstrip())
            first_word = lines[idx].strip().split(None, 1)[0]
            lead_w = 2 if _is_wide(first_word[0]) else _display_width(first_word)
            if screen_width >= 40 and prev_w >= screen_width // 2 and prev_w + 1 + lead_w > screen_width:
                return "wrap"
            return None

        first = at
        while first > 0 and kind_at(first - 1) is not None:
            first -= 1
        while kind_at(first) in ("more", "wrap", "gap"):  # a block cannot start with a continuation
            first += 1
        last = at
        while last + 1 < len(lines) and kind_at(last + 1) is not None:
            last += 1
        while kind_at(last) == "gap":
            last -= 1
        spaced = any(kind_at(i) == "gap" for i in range(first, last + 1))

        # TUIs wrap at spaces and split a word only when it is longer than a whole line (long paths). So a
        # continuation joins without a space only after a full-width line that is one unbroken token. The
        # width comes from lines outside the menu: real screens have a full-width separator above it. In a
        # menu spaced by blank lines the deeper lines are each choice's description.
        outside = [len(line.rstrip()) for j, line in enumerate(lines) if not first <= j <= last]
        width = max(outside, default=0)
        wrap_width = width
        if not numbered_menu:
            block_lengths = [len(lines[j].rstrip()) for j in range(first, last + 1)]
            peak = max(block_lengths, default=0)
            if peak >= 75 and sum(length >= peak - 15 for length in block_lengths) >= 2:
                wrap_width = min(width, peak) if width >= 40 else peak
        labels: list[str] = []
        cursor_index = 0
        for i in range(first, last + 1):
            k = kind_at(i)
            if k == "gap":
                continue
            if k == "wrap" and labels:
                text = lines[i].strip()
                previous = lines[i - 1].rstrip()
                one_token = " " not in previous.strip()
                cut = (one_token and abs(_display_width(previous) - screen_width) <= 1) or (
                    bool(previous) and _is_wide(previous[-1]) and _is_wide(text[0])
                )
                labels[-1] += ("" if cut else " ") + text
                continue
            text = lines[i][column:].strip()
            if k == "more" and labels:
                previous = lines[i - 1]
                one_token = " " not in previous.strip()
                cut = one_token and abs(len(previous.rstrip()) - width) <= 1
                labels[-1] += " · " + text if spaced and labels[-1].count(" · ") == 0 else ("" if cut else " ") + text
                continue
            # A multi-line wrapped user prompt (`> line 1\n  line 2...`) aligns every wrapped line at
            # `column`, looking like an unnumbered list; merge lines that clearly word-wrapped off `previous`.
            prev_len = len(lines[i - 1].rstrip()) if labels else 0
            if (
                not numbered_menu
                and labels
                and i != at
                and not _CHOICE_OPENER.match(text)
                and (
                    (
                        wrap_width >= 40
                        and prev_len >= wrap_width // 2
                        and prev_len + 1 + len(text.split(None, 1)[0]) > wrap_width
                    )
                    or (prev_len >= 60 and text[:1].islower())
                )
            ):
                previous = lines[i - 1]
                one_token = " " not in previous.strip()
                cut = one_token and wrap_width > 0 and abs(prev_len - wrap_width) <= 1
                labels[-1] += ("" if cut else " ") + text
                continue
            if i == at:
                cursor_index = len(labels)
            labels.append(text)
        options = []
        for position, label in enumerate(labels, 1):
            numbered = _NUMBERED.match(label)
            key, text = (numbered.group(1), numbered.group(2)) if numbered else (str(position), label)
            options.append(Option(key=key, label=text.strip()))
        return Menu(options=options, cursor=cursor_index)

    def choose_option(self, state: AgentState, options: list[Option]) -> str | None:
        """A state listed under [approve.prefer] uses only its own patterns (an empty list means a
        person always decides); other states fall back to [approve].default."""
        patterns = self.prefer[state] if state in self.prefer else self.default
        for pattern in patterns:
            for option in options:
                if pattern.search(option.label):
                    return option.key
        return None

    def select_steps(self, menu: Menu, key: str) -> list[Step]:
        """Arrow keys from the highlighted option to `key`, then confirm. Never types digits, so a
        stray keystroke cannot land in the next dialog or the prompt."""
        target = next(i for i, o in enumerate(menu.options) if o.key == key)
        move = self.config.approve.down_key if target > menu.cursor else self.config.approve.up_key
        return [Step(key=move)] * abs(target - menu.cursor) + [Step(key=self.config.approve.confirm_key)]


def inherited_fields() -> list[str]:
    """The RuntimeConfig fields an override leaving them out takes from the shipped file (`Shipped`)."""
    return [name for name, info in RuntimeConfig.model_fields.items() if SHIPPED in info.metadata]


def _load_dir(
    directory: Path | resources.abc.Traversable, source: str, shipped: dict[str, Runtime] | None = None
) -> dict[str, Runtime]:
    found: dict[str, Runtime] = {}
    if not directory.is_dir():
        return found
    for entry in sorted(directory.iterdir(), key=lambda e: e.name):
        if not entry.name.endswith(".toml"):
            continue
        try:
            data = tomllib.loads(entry.read_text())
            rules = data.get("rules")
            if isinstance(rules, list):
                kept = []
                for i, rule in enumerate(rules, 1):
                    try:
                        parsed = RuleConfig.model_validate(rule)
                        ScreenPattern(parsed.name, parsed.pattern, DOTALL)
                        if parsed.sender:
                            ScreenPattern(parsed.name, parsed.sender, MULTILINE)
                        for pattern in parsed.detail or []:
                            ScreenPattern(parsed.name, pattern)
                    except ValueError:
                        logger.error("ignoring invalid rule %d in runtime file %s", i, entry.name)
                        continue
                    kept.append(parsed)
                data["rules"] = kept
            if isinstance(submit := data.get("submit"), dict):
                try:
                    said = SubmitConfig.model_validate(submit)
                    ScreenPattern("submit.box", said.box, MULTILINE)
                    for field, extra in (("image", said.image), ("placeholder", said.placeholder)):
                        if extra:
                            ScreenPattern(f"submit.{field}", extra)
                except ValueError:
                    logger.error("ignoring [submit] in runtime file %s: typed messages are not checked", entry.name)
                    data["submit"] = None  # off, not the shipped one: the owner's file meant something else
            named = data.get("name")
            default = shipped.get(named) if shipped and isinstance(named, str) else None
            if default is not None:
                for name in inherited_fields():
                    data.setdefault(name, getattr(default.config, name))
            config = RuntimeConfig.model_validate(data)
            found[config.name] = Runtime(config, f"{source}:{entry.name}")
        except ValueError as exc:
            # A broken user file must not take the daemon down; log and keep the shipped default.
            logger.error("ignoring runtime file %s: %s", entry.name, exc)
    return found


def load_runtimes(user_dir: Path | None) -> dict[str, Runtime]:
    runtimes = _load_dir(resources.files("muxtower.runtimes") / "defaults", "builtin")
    if user_dir is not None:
        runtimes.update(_load_dir(user_dir, "user", runtimes))
    return runtimes


@lru_cache
def builtin_spec(name: str) -> RuntimeConfig:
    entry = resources.files("muxtower.runtimes") / "defaults" / f"{name}.toml"
    return RuntimeConfig.model_validate(tomllib.loads(entry.read_text()))
