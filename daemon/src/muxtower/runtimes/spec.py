"""Runtime definitions loaded from TOML: shipped defaults in runtimes/defaults/, and the owner's files in
$XDG_CONFIG_HOME/muxtower/runtimes/. An owner's file naming a shipped runtime overlays it: only what it says
changes (`runtimes/overlay.py`), unless it says `replace = true` (then it replaces it, as before); a file with a
new name adds a runtime."""

import copy
import hashlib
import json
import logging
import re
import time
import tomllib
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StrictBool, field_validator, model_validator

from muxtower.agents.logins.registry import LOGIN_ADAPTERS
from muxtower.agents.plugins import PROCESS_PLUGINS
from muxtower.matching import TIMED_OUT, Found, Unfinished
from muxtower.runtimes.concierge_config import (
    OWN_HOST_TOOLS,
    ConciergeConfig,
    checked_concierge,
    within_own_host_tools,
)
from muxtower.runtimes.faint import is_faint
from muxtower.runtimes.ghost import GhostConfig, ghost_only
from muxtower.runtimes.icons import Icon, read_icon, read_marks
from muxtower.runtimes.interaction import Interaction, InteractionConfig
from muxtower.runtimes.kinds import ATOMIC, MERGE_ORDERED_KEYED, MERGE_SET, MERGE_TABLE
from muxtower.runtimes.model_discovery import MODEL_DISCOVERERS
from muxtower.runtimes.model_shown import ModelReader, ModelShown, ModelShownConfig
from muxtower.runtimes.models import APPROVABLE_STATES, DIALOG, PANEL, AgentState, ModeInfo, Option, Queue
from muxtower.runtimes.patterns import DOTALL, MULTILINE, ScreenPattern
from muxtower.runtimes.resets import reset_time, usable_formats
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS
from muxtower.sources.linked import LINKED_PROTOCOLS, pins_loopback
from muxtower.summaries.cli import SUMMARIZERS
from muxtower.tokens.spec import UsageConfig, checked_usage

logger = logging.getLogger("muxtower.runtimes")
SLASH_NAME = re.compile(r"[A-Za-z][\w:-]{0,63}")  # a command word an agent may send (`agent_slash_commands`)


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
    # to held auto-delivery if the dialog is slow to close). Implies `deliver_after` and `hold_input`.
    dismiss_on_input: StrictBool = False
    # This dialog (or panel) replaces the normal input box, so it cannot be one above it: not tried while the box shows.
    replaces_prompt: StrictBool = False
    # This dialog shows under the input box, which stays drawn above it (Antigravity's quota dialog): tried only
    # while the box shows, on the lines below the box's opening (the end of the `prompt` match), never the
    # conversation above it. With `last_lines`, the dialog is that many of those lines.
    below_prompt: StrictBool = False
    # Each choice of its `choices` takes this many lines, all in one column: its label, then its description
    # (a dialog that tells them apart only by colour). The description joins the label ("Switch model ·
    # Continue with another model"); the cursor is only ever on a label.
    choice_lines: int = Field(default=1, ge=1, le=4)
    # When the limit it shows lifts (`Classification.resets_at`): a pattern searched in the text the rule
    # matched, its group "at" (else its first) the time as the screen says it, read with the first of
    # `resets_formats` (strptime) that fits (`runtimes/resets.py`).
    resets: str | None = None
    resets_formats: Annotated[list[str], ATOMIC] = Field(default_factory=list)
    # What kind of prompt it is, when the app shows it its own way (`peer_message`: a message from another
    # agent session, held for the owner to deliver or deny), and who it is from: group 1 of `sender`. `panel`
    # (with a state that asks nothing, `idle`): the agent's own screen the owner opened, e.g. its settings; the
    # agent's state is then what its hooks say, and no choices are read off it (`PANEL`).
    kind: str | None = None
    sender: str | None = None
    # Its choices are a list of settings, each showing its value in one column ("Thinking mode     on"): a line
    # there without a value is a note the list draws, never a choice (`_notes`). Off by default: in another menu
    # (a permission's, a question's) labels with aligned gaps would lose a choice, and with it a way to answer.
    menu_notes: StrictBool = False
    # What it is about, for a rule that knows better than `[context] detail`: tried in their place, on the
    # same text (the dialog from its top line). A dialog the rules do not know by name says its title.
    detail: Annotated[list[str] | None, ATOMIC] = None
    # The keys that say no to this dialog, in place of the runtime's `[deny] send`: for one whose Escape goes
    # somewhere else (Codex's folder trust: back to a screen of its own), never to a refusal.
    deny: Annotated[list[Step] | None, ATOMIC] = None
    # The keys that open a collapsed prompt shown above the input box (`above_prompt = true`, e.g. Codex's
    # `shift+←` for queued async follow-up questions) before answering or dismissing it in the TUI.
    open: Annotated[list[Step], ATOMIC] = Field(default_factory=list)
    # The owner's text waits while it shows, even where the runtime sends text into its dialogs
    # (`hold_dialog_input = false`): one whose Enter would answer it (Codex's folder trust: Enter trusts).
    hold_input: StrictBool = False
    # The agent's workspace-trust dialog, which muxtower may answer for a folder of the team's own repository
    # (`teamtrust/`): a `needs_trust` dialog whose `detail` is the folder it asks about, never one that asks to
    # trust an MCP server, bypass mode or hooks. Needs the runtime's `[trust]`.
    team_trust: StrictBool = False
    # With `team_trust`: the pattern of the choice that trusts the folder, which team trust picks itself (muxtower
    # recommends no trust choice: [approve.prefer] lists none for needs_trust).
    trust_option: str | None = None
    # With `team_trust`: what the dialog says when trusting the folder trusts its whole repository (every worktree,
    # every subfolder). Then, or when it cannot be told (no pattern), team trust compares all of that; only a dialog
    # that surely asks about the folder alone gets the narrower comparison (`teamtrust/compare.py`).
    scope_repository: str | None = None

    @model_validator(mode="after")
    def dialog_flags(self) -> "RuleConfig":
        if (
            self.takes_text or self.login or self.deliver_after or self.dismiss_on_input
        ) and self.state not in APPROVABLE_STATES:
            raise ValueError("dialog flags require a dialog state")
        if self.kind == PANEL and (self.state in APPROVABLE_STATES or self.takes_text or self.login or self.sender):
            raise ValueError("a panel asks nothing: give it a state that is no prompt, and no dialog flags")
        if (self.deliver_after or self.dismiss_on_input) and (self.takes_text or self.login):
            raise ValueError("text and login dialogs cannot deliver held input")
        if (self.deny is not None or self.open or self.hold_input) and self.state not in APPROVABLE_STATES:
            raise ValueError("deny, open and hold_input are for a dialog: give it a dialog state")
        if self.team_trust and (self.state != AgentState.NEEDS_TRUST or not self.detail or not self.trust_option):
            raise ValueError(
                "team_trust is for a needs_trust dialog with a detail pattern (the folder it names) and a trust_option"
            )
        if (self.trust_option or self.scope_repository) and not self.team_trust:
            raise ValueError("trust_option and scope_repository are for a team_trust rule")
        if self.below_prompt and (self.state not in APPROVABLE_STATES or self.replaces_prompt or self.above_prompt):
            raise ValueError("below_prompt is for a dialog under the input box: a dialog state, not replaces_prompt")
        # A reset time is a detail of the rule: what cannot read one drops (logged), never the rule or its file.
        self.resets_formats = usable_formats(self.resets_formats, f"rule {self.name}")
        if bool(self.resets) != bool(self.resets_formats):
            said = "no reset format it can use" if self.resets else "no resets pattern"
            logger.error("ignoring resets of rule %s: %s", self.name, said)
            self.resets, self.resets_formats = None, []
        return self

    @field_validator("pattern")
    @classmethod
    def anchored_lookahead(cls, pattern: str) -> str:
        return _anchored(pattern)

    @field_validator("detail")
    @classmethod
    def anchored_detail(cls, patterns: list[str] | None) -> list[str] | None:
        return [_anchored(p) for p in patterns] if patterns is not None else None

    @field_validator("resets")
    @classmethod
    def anchored_resets(cls, pattern: str | None) -> str | None:
        return _anchored(pattern) if pattern is not None else None


class MenuConfig(BaseModel):
    """How a dialog's choices look: one line starts with the cursor glyph, the other choices sit in the
    same column right above/below it, optionally numbered ("1. Yes")."""

    # A cursor shared with the composer is ambiguous. Only a dialog rule's "choices" capture
    # identifies rows then. Hook-only and free-standing label searches get no targets.
    rule_only: StrictBool = False
    cursor: str = "❯"
    # Other glyphs a dialog of its marks the highlighted choice with, tried when none shows `cursor` (Codex's
    # first-start sign-in uses ">").
    other_cursors: Annotated[list[str], ATOMIC] = Field(default_factory=list)
    search_last_lines: int = 40
    # Lines inside a list that are never a choice, whatever their column (searched in the stripped line): a
    # scroll hint ("↓ 20 more", "▼ 3 more below"), a search field ("⌕ Search settings…"). They end the block.
    not_choices: Annotated[list[str], MERGE_SET] = Field(
        default_factory=lambda: [
            r"^[↑↓▲▼⬆⬇][ \t]*\d+[ \t]+more\b",
            r"^\d+[ \t]+more[ \t]+(?:above|below)\b",
            r"^[⌕🔍]",
        ]
    )

    # The checkbox a choice of a list to tick starts with ("[ ] ", "[✔] ", "◯ "), matched at the choice's text,
    # its whole match the checkbox: the label starts where it ends. In such a list a line indented deeper than
    # the choices continues the one above only from that column on (a wrapped label lines up with the label);
    # one less deep without a checkbox of its own is a row of its own, the list's action (a multi-select's
    # submit row, "    Submit" under "  [✔] docs"). Without any, every deeper line continues the choice above.
    checkboxes: Annotated[list[str], MERGE_SET] = Field(default_factory=list)

    @field_validator("not_choices", "checkboxes")
    @classmethod
    def anchored_patterns(cls, patterns: list[str]) -> list[str]:
        return [_anchored(p) for p in patterns]


class ApproveConfig(BaseModel):
    # Per state: label patterns tried in order; the first matching option is chosen. An empty list means
    # "never pick for me": approving that state needs an explicit option.
    prefer: Annotated[dict[AgentState, list[str]], MERGE_TABLE] = Field(default_factory=dict)
    # Fallback for every state when no preferred label is on screen.
    default: Annotated[list[str], ATOMIC] = Field(default_factory=lambda: [r"^Yes\b"])
    up_key: str = "Up"
    down_key: str = "Down"
    confirm_key: str = "Enter"
    # Key that toggles a multi-select option when it differs from `confirm_key` (e.g. "Space" in TUIs where
    # `confirm_key` submits the question immediately without a separate Next/Submit row). None: `confirm_key` toggles.
    toggle_key: str | None = None
    # Its dialogs pick an option by its number: a digit typed while one shows answers it (the app then sends the
    # digits 1-9 as keys from the terminal view's empty message box, `Capabilities.digits_pick`). Off unless a
    # runtime's dialogs were seen to work so: a digit that does something else there would answer wrongly.
    digits_pick: bool = False


class DenyConfig(BaseModel):
    send: Annotated[list[Step], ATOMIC] = Field(default_factory=lambda: [Step(key="Escape")])


class PanelConfig(BaseModel):
    """The agent's own panel the owner opened (a rule's `kind = "panel"`): the keys that close it. Unset: the
    runtime's `[deny] send`."""

    close: Annotated[list[Step] | None, ATOMIC] = None


class SuggestionConfig(BaseModel):
    """The prompt an agent suggests in its empty input line after a turn (Claude Code draws it faint), and
    the keys that take and send it. Read from the input box's line (`prompt_line`, group 1, on the plain
    screen), and believed only when that line is drawn in `style` (on the screen with its colours): text
    typed there is not."""

    prompt_line: str
    style: str
    accept: Annotated[list[Step], ATOMIC] = Field(default_factory=lambda: [Step(key="Right"), Step(key="Enter")])


class SendQueuedConfig(BaseModel):
    """Messages typed while the agent works wait in its queue; the keys that make it take them in at once, for
    an agent that has such keys. `shown` says a message waits: searched in what is above the input box, its
    last `last_lines` (blank lines dropped). `box_empty` matches the input box only while nothing is typed
    in it: the keys send a half-written draft too."""

    shown: str
    box_empty: str
    keys: Annotated[list[Step], ATOMIC]
    last_lines: int = Field(default=30, ge=1)

    @field_validator("shown", "box_empty")
    @classmethod
    def anchored_patterns(cls, pattern: str) -> str:
        return _anchored(pattern)


class BackgroundTasksConfig(BaseModel):
    """Running background tasks, timers, shells, or subagents shown in the terminal's status area, surfaced in
    the conversation view so the reader can see what is still running without switching to the terminal.
    Each pattern in `lines` is searched across each line of the bottom status window (its group 1 becomes one
    displayed entry); if none matches, `fallback` patterns are tried (e.g. a narrow footer count)."""

    lines: Annotated[list[str], ATOMIC] = Field(default_factory=list)
    # Display-only labels below the composer. Neither keeps an idle session busy.
    goal: str | None = None
    timer: str | None = None
    fallback: Annotated[list[str], ATOMIC] = Field(default_factory=list)
    last_lines: int = Field(default=10, ge=1)
    above_prompt_lines: int = Field(default=0, ge=0)
    require_prompt: bool = False
    max_items: int = Field(default=8, ge=1, le=20)
    # When true, visible background tasks keep an otherwise-idle session in BUSY even after a Stop hook
    # (for runtimes like Claude Code and Codex whose Stop hook does not report whether background work remains).
    keeps_busy: StrictBool = False
    # Patterns matched against extracted `background_tasks` entries that always represent active non-daemon work
    # (for runtimes where `keeps_busy` is false because daemon tasks also appear in the tray).
    keeps_busy_patterns: Annotated[list[str], ATOMIC] = Field(default_factory=list)

    @field_validator("lines", "fallback", "keeps_busy_patterns")
    @classmethod
    def anchored_task_patterns(cls, patterns: list[str]) -> list[str]:
        return [_anchored(p) for p in patterns]


class SubmitConfig(BaseModel):
    """How to tell that a message typed into the input box was sent (`terminal/submit.py`). Characters that reach
    the agent in one read with the Enter behind them can be taken for a paste, the Enter for a new line in it
    (Claude Code past about 64 characters, CJK or not): the message then sits in the box, unsent. Proof that it
    went: one of `hook_events` after it was typed, or the box no longer holding it. Without proof after
    `retry_after` seconds, while the box holds exactly what was typed (whitespace aside: the box wraps; or
    `pasted`, the agent's token for it), the `retry_key` is pressed, up to `retries` times, `give_up_after` seconds
    after the first and twice as long after each next; still there then, the session says "typed but not sent"
    (`Session.unsent`). A box holding anything else is never touched.

    What it cannot tell: a hook that does not say its prompt counts whatever prompt it is for; and without `pasted`,
    a box that shows a paste as a token never holds it exactly, so no Enter is pressed for it again. Nor for words
    the terminal draws as others (Codex in tmux, an emoji joined of several)."""

    # The input box at the bottom of the screen, group 1 what is typed in it (searched in the last `last_lines`).
    box: str
    last_lines: int = Field(default=40, ge=4)
    # A picture pasted in shows in the box as this (Claude Code: "[Image #2]"); without it a message with
    # pictures is not checked.
    image: str | None = None
    # A long paste shows in the box as this, not as its text, spaces as drawn. It must say how much was pasted, or it
    # could be the owner's own paste: the group `lines` (its new lines; not matched: none), `all_lines` (one more than
    # them, for an agent that cuts the outer ones off first: so are they here before the paste) or `chars` (its
    # characters).
    pasted: str | None = None
    # The box's first line, with its colours, while it shows a placeholder or a suggestion (drawn faint), not
    # typed text. A message is typed only into an empty box: one holding text (a draft, an unsent message)
    # refuses it (409), as what is typed would join it. Without it, any text there counts as typed.
    placeholder: str | None = None
    # Ghost text (a placeholder, a suggested prompt) by how it is drawn and where the cursor is, for an agent
    # that draws it in more than one style (`runtimes/ghost.py`); a box holding only that is empty too.
    ghost: Annotated[GhostConfig | None, MERGE_TABLE] = None
    hook_events: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    retry_key: str = "Enter"
    retry_after: float = Field(default=1.5, ge=0.2, le=10)
    give_up_after: float = Field(default=2.0, ge=0.2, le=10)
    retries: int = Field(default=2, ge=1, le=4)

    @field_validator("box", "image", "pasted", "placeholder")
    @classmethod
    def anchored_patterns(cls, pattern: str | None) -> str | None:
        return _anchored(pattern) if pattern else pattern

    @field_validator("pasted")
    @classmethod
    def says_how_much(cls, pattern: str | None) -> str | None:
        if pattern and not any(f"(?P<{name}>" in pattern for name in ("lines", "all_lines", "chars")):
            raise ValueError("pasted needs a group named lines, all_lines or chars")
        return pattern

    def wait_after(self, presses: int) -> float:
        """Seconds to look for proof after the first Enter (0 pressed again), or after the nth one pressed again."""
        return self.retry_after if presses == 0 else self.give_up_after * 2 ** (presses - 1)

    @property
    def verdict_after(self) -> float:
        """Seconds from the first Enter to "typed but not sent", at the longest."""
        return sum(self.wait_after(n) for n in range(self.retries + 1))


class TrustConfig(BaseModel):
    """What a folder makes its agent run once it is trusted, compared with a team folder's before muxtower
    trusts it for the owner (`teamtrust/compare.py`). Paths are relative to a folder, looked up at every level from
    the folder up to its work tree's root, and at any depth of every worktree the trust covers."""

    # Files muxtower reads as settings: each absent in both, or byte-identical; and none may define a command.
    settings: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # Directories (skills, hooks…): each absent, or a byte-identical subset of the team folder's.
    directories: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # In a settings file (a JSON object), a key that runs commands once trusted (hooks, a helper, plugins), at
    # its top level: present and not empty or false, the owner answers. One ending in `*` is a suffix match
    # from the start (`*Helper`: any key ending in Helper).
    command_keys: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # In a settings file, an object of servers (`mcpServers`): any one with a `command` or `args` runs one.
    server_keys: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # In a settings file, the list of what the agent may run without asking (dotted: `permissions.allow`), and the
    # tools whose rules there decline (`Bash`: the entry `Bash`, or `Bash(…)`): settings that pre-approve them.
    allow_key: str = ""
    allow_rules: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # Folder names never looked into when every [trust] item of a repository is searched for at any depth
    # (dependencies and build output, which the repository's own files do not hold): `node_modules`.
    prune: Annotated[list[str], MERGE_SET] = Field(default_factory=list)

    @field_validator("settings", "directories")
    @classmethod
    def relative(cls, paths: list[str]) -> list[str]:
        for path in paths:
            parts = path.strip("/").split("/")
            if path.startswith("/") or not path.strip("/") or ".." in parts or "." in parts:
                raise ValueError(f"{path!r}: a path relative to a folder, inside it")
        return [p.strip("/") for p in paths]

    @field_validator("prune")
    @classmethod
    def names(cls, names: list[str]) -> list[str]:
        for name in names:
            if not name or "/" in name or name in (".", "..", ".git"):
                raise ValueError(f"{name!r}: a folder's name")
        return names


class BusyInputConfig(BaseModel):
    """How a message is submitted while the agent works (`busy`), in place of plain Enter. `steer` sends it
    into the running turn; `queue` queues it for after the current step. An empty list falls back to Enter."""

    steer: Annotated[list[Step], ATOMIC] = Field(default_factory=list)
    queue: Annotated[list[Step], ATOMIC] = Field(default_factory=list)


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
    detail: Annotated[list[str], ATOMIC] = Field(default_factory=list)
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


class ServerConfig(BaseModel):
    """The pane's agent serves an API muxtower links to (`sources/linked.py`): which protocol, the arguments that
    make it listen (on 127.0.0.1, its port found through procfs), and how it is told its password (an
    environment variable, through the launch file: never argv)."""

    protocol: str  # a key of LINKED_PROTOCOLS
    args: Annotated[list[str], ATOMIC] = Field(default_factory=list)
    password_env: str = Field(min_length=1, pattern=r"^[A-Z_][A-Z0-9_]*$")
    username: str = Field(min_length=1)


class StopConfig(BaseModel):
    """What follows when muxtower closes a session's pane (`sessions/stopping.py`). tmux's hangup is all an
    agent gets unless `escalate`: then, `grace_seconds` later, the processes the pane ran that still run get
    SIGTERM, and `grace_seconds` after that SIGKILL, by pid, each checked to be the same process.

    It ends everything the pane started, to 8 generations (`infra/reaper.py`): the agent, its tools, and any
    server or watcher the agent spawned that outlived the pane. A runtime TOML that turns it on says so."""

    grace_seconds: float = Field(default=5.0, ge=1, le=60)
    escalate: StrictBool = False


PermissionNotify = Literal["always", "defer", "skip"]


class PermissionMode(BaseModel):
    """A way to start the agent with more or less asked of the owner: what it adds to the command line."""

    id: str
    label: str
    args: Annotated[list[str], ATOMIC]
    dangerous: bool = False  # nothing asked, or nothing sandboxed: warned about, never an agent's to pick
    usual: bool = False  # what the agent does when its own settings say nothing (its place in the order)
    menu_order: int | None = Field(default=None, ge=0)  # presentation only, never used for permission checks
    # How push notifications handle mid-turn `needs_permission` in this mode:
    # - "always": notify after the normal short debounce
    # - "defer": agent auto-approves most calls (e.g. guardian/auto); notify only if it stays waiting or shows a dialog
    # - "skip": mode bypasses/skips permissions; never push mid-turn `needs_permission` alerts
    permission_notify: PermissionNotify = "always"

    def info(self) -> ModeInfo:
        return ModeInfo(id=self.id, label=self.label, dangerous=self.dangerous, menu_order=self.menu_order)


class ModelOption(BaseModel):
    """A known model choice for a runtime, shown alongside any dynamically discovered models."""

    id: str
    label: str


class EffortOption(BaseModel):
    """A reasoning effort level accepted by a runtime at launch."""

    id: str
    label: str


class LaunchDefaultsConfig(BaseModel):
    """Where a runtime's own CLI stores its configured default model and effort inside `agent_home`, or, for one
    with no account home, inside `folder` under the user's home."""

    folder: str | None = None

    file: str
    format: Literal["json", "toml"] = "json"
    model_key: str | None = None
    effort_key: str | None = None

    @field_validator("file", "folder")
    @classmethod
    def _relative_file(cls, value: str) -> str:
        parts = Path(value).parts
        if Path(value).is_absolute() or not value.strip() or ".." in parts:
            raise ValueError(f"{value!r}: must be a relative file inside agent_home")
        return value


@dataclass(frozen=True)
class Shipped:
    """Marks a RuntimeConfig field that a `replace = true` file leaving it out takes from the shipped file of the
    same name. An overlay (every other owner's file naming a shipped runtime) needs none of it: whatever it leaves
    out is the shipped file's (`runtimes/overlay.py`). It stays so a replacing file behaves as every owner's file
    did before overlays, and the migration guard (`runtimes/migration.py`) computes that result with it. These say
    what the agent and its CLI are and do (accounts, options, how it takes input); what reads the screen (rules,
    prompt, menu, approve, …) is a replacing file's own."""


SHIPPED = Shipped()
# What a session's command line and environment take from its runtime besides `binary`, its hooks' harness and its
# accounts: for the concierge always the shipped file's (`Runtime.for_concierge`).
CONCIERGE_LAUNCH = (
    "name_args", "name_options", "prompt_args", "resume", "option_values", "mcp_env", "mcp_env_merge", "server",
)  # fmt: skip
LABEL_CHARS = 40  # a runtime's label: longer, it is dropped (its name shows), logged


class RuntimeConfig(BaseModel):
    name: str
    # Its name as people read it ("Claude Code"): what the app and the agents' tools show. None: `name`.
    label: Annotated[str | None, SHIPPED] = Field(default=None, max_length=LABEL_CHARS)
    # Its mark: a single-colour SVG file beside this TOML ("claude.svg"), checked at load (`runtimes/icons.py`;
    # one that cannot be used is no mark, logged). An override leaving it out keeps the shipped file's mark.
    # A mark in the owner's marks folder (`read_marks`) wins over it.
    # None: the app's generic mark. Shipped: its file is read beside the shipped TOML, not the copy (`_load_dir`).
    icon: Annotated[str | None, SHIPPED] = None
    binary: str
    # Whether panes running `binary` outside muxtower are auto-adopted into the session list (`reconcile.py`).
    # False lets a runtime (such as a manual `shell` runtime) still be launched on demand without adopting every
    # background shell pane in tmux.
    adopt: bool = True
    hooks: str | None = None  # name of a hook integration, e.g. "claude-code"
    # An agent can connect to the team without reporting hook events. Its inline configuration
    # refers to the session token by environment variable, so it never contains credentials.
    mcp_env: Annotated[dict[str, str], SHIPPED, MERGE_TABLE] = Field(default_factory=dict)
    # Variables of `mcp_env` holding JSON that the session may already inherit (the owner's own), each with
    # the dotted path of the object whose entries muxtower's replace one by one ("mcp": its "muxtower"
    # server replaces theirs; their other servers and keys stay). Not named here: muxtower's value replaces.
    mcp_env_merge: Annotated[dict[str, str], SHIPPED, MERGE_TABLE] = Field(default_factory=dict)
    # The arguments that hand the agent its first prompt ("{prompt}" in them, as in `name_args`): one each, never
    # split again, so `["--prompt={prompt}"]` and `["-p", "{prompt}"]` both work. Empty: it goes last, after `--`,
    # which the runtime does not say it reads (logged at load, and said where a first prompt is given).
    prompt_args: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    account_home_env: Annotated[str | None, SHIPPED] = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    account_default_folder: Annotated[str | None, SHIPPED] = None
    auth_overrides: Annotated[list[str], SHIPPED, MERGE_SET] = Field(default_factory=list)
    # What a Claude Code session passes to the processes it starts (its provider, its gateway, its models), as
    # names or `*` patterns: not passed on to the tmux server or any agent when the daemon was started inside one
    # (`infra/tmux.py` `drop_provider_env`), and unset in a server that still has them. Never touched otherwise.
    inherited_provider_env: Annotated[list[str], SHIPPED, MERGE_SET] = Field(default_factory=list)
    login_command: Annotated[str | None, SHIPPED] = None
    login_check: Annotated[str | None, SHIPPED] = None
    # The subscription its logins are signed into, whose usage is read (`subscriptions/`: "claude", "codex");
    # None: no plan. An unknown one turns off that runtime's plan usage, logged (`subscriptions/wiring.py`).
    plan: Annotated[str | None, SHIPPED] = None

    # The permission mode a trigger's session starts in unless `triggers.start_mode` says (one of
    # `permission_modes`; another is dropped at load, logged). None: the launch default.
    trigger_start_mode: Annotated[str | None, SHIPPED] = None
    # How this runtime's CLI summarizes long replies, when `summaries.provider` names it: an adapter of
    # `summaries/cli.py` SUMMARIZERS ("claude-print", "codex-exec"); another is dropped at load, logged.
    summarizer: Annotated[str | None, SHIPPED] = None
    # What links its panes to its own files (session, transcript, name): an adapter of `agents/plugins.py`
    # PROCESS_PLUGINS ("claude", "codex"); another is dropped at load, logged. None: no such plugin.
    processes: Annotated[str | None, SHIPPED] = None
    # How its transcript files are read: a format of `sessions/transcript_formats.py` TRANSCRIPT_FORMATS
    # ("claude-jsonl", "codex-rollout"); another is dropped at load, logged. None: told by a file's name.
    # It travels with `processes`: the plugin finds a pane's transcript, this reads it (one without, warned).
    transcript: Annotated[str | None, SHIPPED] = None
    # How its sessions' token usage and context pressure are read (`tokens/spec.py`): a reader of its logs, the
    # model windows and API prices (an estimate), where it keeps its auto-compact window. None: none shown.
    usage: Annotated[UsageConfig | None, SHIPPED, MERGE_TABLE] = None
    # Whether, and how, it can host the concierge (`runtimes/concierge_config.py`). None: it cannot.
    concierge: Annotated[ConciergeConfig | None, SHIPPED, MERGE_TABLE] = None

    @property
    def display_label(self) -> str:
        """Its name as people read it: `label`, else `name`."""
        return self.label or self.name

    @field_validator(
        "label",
        "trigger_start_mode",
        "summarizer",
        "processes",
        "transcript",
        "rename_command",
        "clear_command",
        "fork_command",
        "login_command",
        "login_check",
        "account_home_env",
        "account_default_folder",
        "plan",
        mode="before",
    )
    @classmethod
    def empty_is_off(cls, value: object) -> object:
        """TOML has no null: "" turns off a shipped text field in an owner's runtime file."""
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
        if any(not re.fullmatch(r"[A-Za-z_*][A-Za-z0-9_*]*", name) for name in self.inherited_provider_env):
            raise ValueError("inherited_provider_env holds environment variable names, `*` allowed")
        return self

    default_state: AgentState = AgentState.UNKNOWN
    auto_approve_states: Annotated[list[AgentState], MERGE_SET] = Field(default_factory=list)
    # Seconds between typed text and the Enter that sends it. A TUI that takes quickly typed characters
    # for a paste (Codex) turns an Enter right behind them into a new line instead of sending.
    enter_delay: Annotated[float, SHIPPED] = Field(default=0.0, ge=0, le=2)
    # Fallback text typed before submitting an image-only message (when the agent's TUI detaches pasted image
    # paths into a separate attachment bar, leaving the prompt box empty so Enter would be ignored).
    image_only_text: Annotated[str | None, SHIPPED] = None
    # Closing its pane: the hangup only (None, or `escalate = false`), or then SIGTERM and SIGKILL (`StopConfig`).
    stop: Annotated[StopConfig | None, SHIPPED, MERGE_TABLE] = None
    # How to tell that a typed message was sent, and send it again with one more Enter when it was not
    # (`SubmitConfig`). None: nothing is checked (as before 0.1.273).
    submit: Annotated[SubmitConfig | None, SHIPPED, MERGE_TABLE] = None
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

    # The screen itself saying the last turn was stopped, though no hook will (Antigravity sends none on Escape):
    # searched in what is above the input box when the screen shows no work and no dialog. It ends a "working" the
    # hooks still hold, whatever is typed in the box since.
    stopped_turn: Annotated[str | None, SHIPPED] = None

    # A message sent while one of its dialogs shows waits until it closes (typed in, it would answer it).
    hold_dialog_input: Annotated[StrictBool, SHIPPED] = True
    # Its own command that retitles the conversation (Claude Code: `/rename <name>`): typed in, idle, when
    # the owner renames a session in muxtower (`sessions/titles.py`). None: it has no such command.
    rename_command: Annotated[str | None, SHIPPED] = None
    # Its own command that starts an empty conversation in the same process (Claude Code's /clear): what Fresh
    # start types (`sessions/fresh_start.py`). None: it has none, and Fresh start is not offered.
    clear_command: Annotated[str | None, SHIPPED] = None
    # The `source` its SessionStart hook gives for a conversation the clear command started (Claude Code: "clear"):
    # with a conversation id other than the one before, that is the clear taking effect. Never "compact" or "resume",
    # which go on a conversation. Empty: none is known, and Fresh start is not offered.
    cleared_sources: Annotated[list[str], SHIPPED, MERGE_SET] = Field(default_factory=list)
    # Only for a runtime with `[server]`: while its pane is linked, its slash commands are its terminal's, not its
    # server's. A slash command (`/compact`, one word after the slash, never a path: `slash/syntax.py`) is
    # typed into its terminal, not sent over the link (OpenCode's /compact, /new, /sessions are its TUI's), held
    # while it works as any message; the messages after it are typed too until its server shows activity (a
    # /new switches the TUI's session unseen). Unlinked, every message is typed anyway.
    slash_via_terminal: Annotated[StrictBool, SHIPPED] = False
    # Its prompt takes a message of several lines, pasted (`terminal/service.py`: tmux `paste-buffer -p`, which
    # turns each line feed into a carriage return), as one prompt: it turns on bracketed paste (mode 2004), so tmux
    # wraps the paste and its line breaks are no Enter. Only then is text from anyone but the owner checked for a
    # slash command by its start alone; otherwise every line's start (`sessions/shell_prefix.py`), as a later line
    # of a paste it does not take whole runs as a prompt of its own. Set where the agent was seen to turn it on.
    paste_is_one_prompt: Annotated[StrictBool, SHIPPED] = False
    # Its prompt runs a line that starts with `!` as a shell command (Claude Code): the app offers to put code in so.
    bang_commands: Annotated[StrictBool, SHIPPED] = False
    # What its prompt runs as a shell command when input starts with it ("!" in Claude Code, Codex and OpenCode,
    # as each one's docs say), outside its tools: no tool list, hook or permission rule sees it. muxtower refuses
    # text from anyone but the owner that would start a line with one (`sessions/shell_prefix.py`). Merged as a
    # set: an owner's file adds prefixes, never takes the shipped ones away.
    shell_prefixes: Annotated[list[str], SHIPPED, MERGE_SET] = Field(default_factory=list)

    @field_validator("shell_prefixes")
    @classmethod
    def _shell_prefixes(cls, value: list[str]) -> list[str]:
        if any(not p or len(p) > 8 or p != p.strip() or not p.isprintable() for p in value):
            raise ValueError("shell_prefixes are 1 to 8 printable characters, no surrounding whitespace")
        return value

    # The slash commands anyone but the owner may send its sessions (an agent's message, task or first prompt, a
    # trigger's, the Inbox's), each without its "/": text that starts with any other is refused
    # (`sessions/shell_prefix.py`; with `paste_is_one_prompt`, a later line that starts with "/" is prose). Only
    # those that change nothing outside the conversation: a skill or custom command can run shell commands as it
    # loads, and others change settings, permissions or sign-in. Merged as a set: an owner's file adds commands
    # (theirs to allow), never takes the shipped ones away.
    agent_slash_commands: Annotated[list[str], SHIPPED, MERGE_SET] = Field(default_factory=list)

    @field_validator("agent_slash_commands")
    @classmethod
    def _agent_slash_commands(cls, value: list[str]) -> list[str]:
        if any(not SLASH_NAME.fullmatch(c) for c in value):
            raise ValueError('agent_slash_commands are command words without their "/" (letters, digits, - _ :)')
        return value

    # ← at its empty prompt moves the conversation to the background (Claude Code 2.1.322+): the app asks first.
    left_backgrounds: Annotated[StrictBool, SHIPPED] = False
    # A pane of it also linked to a thread (`Session.remote_id`) is a thread of the agent's own shared server
    # (Codex): messages go to that thread whole, and archiving closes only the pane. Otherwise the link is
    # Remote Control, which would hand an owner's message over as another session's: the pane is typed into.
    side_fork: Annotated[str, SHIPPED] = ""
    linked_thread: Annotated[StrictBool, SHIPPED] = False
    # Where its conversation went on is looked up from its transcripts (Claude Code moves to a new file on
    # /clear, /compact or a resume), and the lookups kept (`recovery/resumable.py`).
    lookup_continued_transcript: Annotated[StrictBool, SHIPPED] = False
    # Continue in terminal resumes a Remote Control session's conversation with it (`continuing/`): exactly
    # one runtime may say so, else the feature is off, logged (`continuing.place.continuing_runtime`).
    continues_remote_control: Annotated[StrictBool, SHIPPED] = False
    # What stops its turn in its pane (POST /interrupt), sent as `[deny] send` is. Empty: it cannot be
    # interrupted from muxtower (`Capabilities.interrupt` false); no default in code.
    interrupt: Annotated[list[Step], SHIPPED, ATOMIC] = Field(default_factory=list)
    # Its agent serves an API muxtower links to, one link per pane (`ServerConfig`). An unknown protocol is
    # dropped at load, logged: the runtime then runs unlinked (its screen rules), as without one.
    server: Annotated[ServerConfig | None, SHIPPED, MERGE_TABLE] = None
    rules: Annotated[list[RuleConfig], MERGE_ORDERED_KEYED("name")] = Field(default_factory=list)
    # What runs once a folder is trusted, for a rule with `team_trust` (`TrustConfig`). The copy's own, as rules are.
    trust: Annotated[TrustConfig | None, MERGE_TABLE] = None
    # Starting it again after its machine restarted (`sessions/interrupted.py`): what resumes a conversation
    # (followed by its id), and which options take a value, to tell them from a first prompt (never resent).
    resume: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    # Starting a new independent session forked from an existing conversation (`sessions/fork.py`): argv tokens
    # containing `{agent_id}` (e.g. `["--resume", "{agent_id}", "--fork-session"]`).
    fork_args: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    # For a runtime without a CLI fork flag: a TUI slash command typed into a fresh pane started with `resume`
    # once it reaches its idle prompt (e.g. `"/fork"`). Requires `resume`.
    fork_command: Annotated[str | None, SHIPPED] = None
    option_values: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    # The name muxtower gives a session, handed to the agent as it starts ("{name}" in them), so its own
    # title (Claude Code's prompt box, claude.ai's Remote Control list) says the same; not when the
    # arguments already give one (`name_options`).
    name_args: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    name_options: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    # The agent's input box, as it shows at the bottom (a match starts at its first line). A dialog either
    # takes its place, or (`panel_rule`) sits right above it, framed by rule lines. While the box shows,
    # rules for a dialog see only that framed panel, or nothing: the words a dialog uses, quoted in a reply
    # or a diff above the box, do not make one.
    sleep_empty_box: Annotated[str | None, SHIPPED] = None  # a visibly empty editor for runtimes without submit rules
    prompt: str | None = None
    prompt_last_lines: int = Field(default=12, ge=1)
    # Says that a draft is on the screen where `prompt` does not make the box out: searched in the whole screen, and
    # then nothing in the draft is read as a dialog. None: `prompt` itself is looked for there.
    prompt_start: str | None = None
    panel_rule: str | None = None  # a line that frames the box and a panel above it, e.g. '^─{8,}\s*$'
    panel_lines: int = Field(default=25, ge=1)  # the tallest such panel
    menu: Annotated[MenuConfig, MERGE_TABLE] = Field(default_factory=MenuConfig)
    context: Annotated[ContextConfig, MERGE_TABLE] = Field(default_factory=ContextConfig)
    suggestion: Annotated[SuggestionConfig | None, MERGE_TABLE] = None
    send_queued: Annotated[SendQueuedConfig | None, MERGE_TABLE] = None
    background_tasks: Annotated[BackgroundTasksConfig | None, MERGE_TABLE] = None
    # Where its screen says the model and effort it works with now (`runtimes/model_shown.py`).
    model_shown: Annotated[ModelShownConfig | None, MERGE_TABLE] = None

    busy_input: Annotated[BusyInputConfig | None, SHIPPED, MERGE_TABLE] = None
    approve: Annotated[ApproveConfig, MERGE_TABLE] = Field(default_factory=ApproveConfig)
    deny: Annotated[DenyConfig, MERGE_TABLE] = Field(default_factory=DenyConfig)
    panel: Annotated[PanelConfig, MERGE_TABLE] = Field(default_factory=PanelConfig)
    # A live interaction area at the bottom (`runtimes/interaction.py`): a footer of key hints, or a cursor on a list
    # of choices, is the agent waiting on the owner even where no rule knows the dialog. Its own table, not `[menu]`.
    interaction: Annotated[InteractionConfig, MERGE_TABLE] = Field(default_factory=InteractionConfig)
    # The permission modes it can be started in, least to most permissive (`sessions/launch.py`).
    permission_modes: Annotated[list[PermissionMode], MERGE_ORDERED_KEYED("id")] = Field(default_factory=list)
    # Model and effort options (`sessions/launch.py`, `runtimes/model_discovery.py`).
    model_args: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    model_options: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    models: Annotated[list[ModelOption], SHIPPED, MERGE_ORDERED_KEYED("id")] = Field(default_factory=list)
    model_discovery: Annotated[str | None, SHIPPED] = None
    models_command: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    effort_args: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    effort_options: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    effort_levels: Annotated[list[EffortOption], SHIPPED, MERGE_ORDERED_KEYED("id")] = Field(default_factory=list)
    default_model: Annotated[str | None, SHIPPED] = None
    default_effort: Annotated[str | None, SHIPPED] = None
    launch_defaults: Annotated[LaunchDefaultsConfig | None, SHIPPED, MERGE_TABLE] = None

    @model_validator(mode="after")
    def _model_and_effort_options(self) -> "RuntimeConfig":
        if self.model_args and not any("{model}" in part for part in self.model_args):
            raise ValueError("model_args must include a {model} placeholder")
        if self.effort_args and not any("{effort}" in part for part in self.effort_args):
            raise ValueError("effort_args must include an {effort} placeholder")
        if self.model_discovery is not None and self.model_discovery not in MODEL_DISCOVERERS:
            raise ValueError(f"unknown model_discovery {self.model_discovery!r}")
        return self

    @property
    def can_fork(self) -> bool:
        """Whether this runtime can branch an existing conversation into a new session."""
        return bool(self.fork_args) or bool(self.fork_command and self.resume)

    @model_validator(mode="after")
    def _fork_options(self) -> "RuntimeConfig":
        if self.fork_args and not any("{agent_id}" in part for part in self.fork_args):
            raise ValueError("fork_args must include an {agent_id} placeholder")
        if self.fork_command and not self.resume:
            raise ValueError("fork_command requires resume")
        return self


@dataclass
class Menu:
    options: list[Option]
    cursor: int  # index of the highlighted option
    end: int = -1  # the block's last line, in the lines it was read from (-1: not said)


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
    # When the limit it shows lifts, read off the screen by the rule's `resets`: None when not said.
    resets_at: datetime | None = None
    # The input box shows at the bottom (True), does not (False), or the runtime names none (None): what tells the
    # merge with hooks that a prompt they reported is over (`sessions/live.py`).
    box_shown: bool | None = None
    # The turn was stopped and no hook says so (`stopped_turn`): the screen's word ends the hooks' "working".
    ends_turn: bool = False

    # Matched an approvable rule shown above the still-visible input box (e.g. a queued async question banner
    # while the agent keeps working): the composer remains focused, and active-work hooks do not clear it.
    above_prompt: bool = False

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


_NUMBER_HEAD = re.compile(r"\d+\.[ \t]+")


_RULE_LINE = re.compile(r"^[ \t]*─{8,}[ \t]*$")


def _cells(text: str) -> int:
    """How many terminal cells `text` takes: a wide (East Asian) character two."""
    return sum(2 if _wide(c) else 1 for c in text)


def _wide(*chars: str) -> bool:
    """Every one of `chars` is a wide (East Asian) character."""
    return all(len(c) == 1 and unicodedata.east_asian_width(c) in ("W", "F") for c in chars)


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


_VALUE = re.compile(r"\S[ \t]{2,}(?=\S)")  # the gap between a setting's name and its value


def _notes(lines: list[str], block: range, cursor: int, column: int, is_choice: Callable[[int], bool]) -> set[int]:
    """The lines of a list of settings that are notes, not choices: where (nearly) every choice shows its value
    in one column ("Thinking mode        on"), a line in that list without one ("Thinking can't be turned off
    for this model") is a remark the list draws, which the cursor never lands on. Other lists have none."""
    values: dict[int, int | None] = {}
    for i in block:
        if is_choice(i):
            gap = _VALUE.search(lines[i], column)
            values[i] = gap.end() if gap else None
    columns = [c for c in values.values() if c is not None]
    if len(columns) < 3:
        return set()
    common = max(set(columns), key=columns.count)
    if columns.count(common) * 3 < len(values) * 2:
        return set()
    return {i for i, c in values.items() if c is None and i != cursor}


INTERACTION_RULE = "interaction"  # `matched_rule` of a dialog told by its live interaction area (`[interaction]`)
CHOSEN = "✔"  # marks the choice in effect (Claude Code's theme), next to the cursor or on its own


class Runtime:
    """A runtime with its screen rules compiled."""

    def __init__(
        self, config: RuntimeConfig, source: str, icon: Icon | None = None, origins: dict[str, str] | None = None
    ) -> None:
        self.config = config
        self.source = source
        self.icon = icon  # `config.icon`, read and checked
        # Where each rule comes from: "shipped", "user" or "shipped+user" (an overlay's, `runtimes/overlay.py`).
        whose = "user" if source.startswith("user:") else "shipped"
        self.origins = origins if origins is not None else {r.name: whose for r in config.rules}
        # The shipped runtime an owner's file changes (an overlay, or `replace = true`): its launch is the
        # concierge's (`for_concierge`). None: a shipped runtime, or a new one of the owner's.
        self.shipped: RuntimeConfig | None = None

        def one(field: str, pattern: str, flags: int = 0) -> ScreenPattern:
            return ScreenPattern(f"{config.name}: {field}", pattern, flags)

        def maybe(field: str, pattern: str | None, flags: int = 0) -> ScreenPattern | None:
            return one(field, pattern, flags) if pattern else None

        def each(field: str, patterns: list[str]) -> list[ScreenPattern]:
            return [one(f"{field}[{i}]", p) for i, p in enumerate(patterns)]

        self.rules = [(r, one(f"rule {r.name}", r.pattern, DOTALL)) for r in config.rules]
        self.senders = {r.name: one(f"rule {r.name} sender", r.sender, MULTILINE) for r in config.rules if r.sender}
        self.details = {r.name: each(f"rule {r.name} detail", r.detail) for r in config.rules if r.detail is not None}
        self.resets = {r.name: one(f"rule {r.name} resets", r.resets, MULTILINE) for r in config.rules if r.resets}
        self.deliver_after = frozenset(r.name for r, _ in self.rules if r.deliver_after or r.dismiss_on_input)
        self.trust_options = {
            r.name: one(f"rule {r.name} trust_option", r.trust_option) for r in config.rules if r.trust_option
        }
        self.repository_scopes = {
            r.name: one(f"rule {r.name} scope_repository", r.scope_repository, DOTALL)
            for r in config.rules
            if r.scope_repository
        }
        self.sleep_empty_box = maybe("sleep_empty_box", config.sleep_empty_box, MULTILINE)
        self.prompt = maybe("prompt", config.prompt, MULTILINE)
        self.prompt_start = maybe("prompt_start", config.prompt_start, MULTILINE) or self.prompt
        self.has_dialogs = self.prompt is not None or any(r.state in APPROVABLE_STATES for r, _ in self.rules)
        self.panel_rule = maybe("panel_rule", config.panel_rule)
        self.stopped_turn = maybe("stopped_turn", config.stopped_turn, MULTILINE)
        self.prefer = {state: each(f"approve.prefer.{state}", ps) for state, ps in config.approve.prefer.items()}
        self.default = each("approve.default", config.approve.default)
        said = config.suggestion
        self.suggestion_line = one("suggestion.prompt_line", said.prompt_line) if said else None
        self.suggestion_style = one("suggestion.style", said.style) if said else None
        queued = config.send_queued
        self.queued_shown = one("send_queued.shown", queued.shown) if queued else None
        self.queued_box_empty = one("send_queued.box_empty", queued.box_empty) if queued else None
        bg = config.background_tasks
        self.timer_status = maybe("background_tasks.timer", bg.timer) if bg else None
        self.goal_status = maybe("background_tasks.goal", bg.goal) if bg else None
        self.background_task_lines = each("background_tasks.lines", bg.lines) if bg else []
        self.background_task_fallback = each("background_tasks.fallback", bg.fallback) if bg else []
        self.background_task_keeps_busy = (
            each("background_tasks.keeps_busy_patterns", bg.keeps_busy_patterns) if bg else []
        )
        self.model_reader = ModelReader.of(config.name, config.model_shown) if config.model_shown else None
        # Its patterns here too, as the interaction's below: their timing test finds them.
        reader = self.model_reader
        self.model_patterns = [*reader.below, *reader.above, reader.logged] if reader else []
        submit = config.submit
        self.submit_box = one("submit.box", submit.box, MULTILINE) if submit else None
        self.submit_image = maybe("submit.image", submit.image) if submit else None
        self.submit_pasted = maybe("submit.pasted", submit.pasted) if submit else None
        self.submit_placeholder = maybe("submit.placeholder", submit.placeholder) if submit else None
        context = config.context
        self.context_top = maybe("context.top", context.top)
        self.context_tool = maybe("context.tool", context.tool)
        self.context_stop = maybe("context.tool_stop", context.tool_stop)
        self.context_detail = each("context.detail", context.detail)
        self.not_choices = each("menu.not_choices", config.menu.not_choices)
        self.checkboxes = each("menu.checkboxes", config.menu.checkboxes)
        self.interaction = Interaction(config.name, config.interaction)
        # Kept here too, so whatever walks a runtime's patterns (their timing test) finds them.
        self.interaction_patterns = [*self.interaction.hints, *self.interaction.not_footer, *self.interaction.chrome]
        # Tried right after the last rule that asks something, before the rules for work and errors.
        asking = [i for i, (r, _) in enumerate(self.rules) if r.state in APPROVABLE_STATES]
        self.interaction_at = asking[-1] + 1 if asking else 0
        # A footer under the box is a dialog's, so that is no box; not for a runtime whose dialogs show under it.
        self.footer_guard = self.interaction.declared and not any(r.below_prompt for r in config.rules)
        self._footer_guard_logged = False

    @property
    def name(self) -> str:
        return self.config.name

    @property
    def from_shipped(self) -> bool:
        """A shipped runtime, as shipped or under an owner's file (an overlay, `replace = true`); not one of the
        owner's own. Only such a runtime hosts the concierge unless the owner names another (`concierge/launch.py`)."""
        return self.source.startswith("builtin:") or self.shipped is not None

    def for_concierge(self) -> "Runtime":
        """This runtime as the concierge is started with it: what else goes on its command line or into its
        environment (`CONCIERGE_LAUNCH`) is the shipped file's, never an owner's file's, so nothing there undoes
        its confinement (its `[concierge]` args come before a first prompt and a resume, which would win)."""
        if self.shipped is None:
            return self
        pinned = self.config.model_copy(update={k: getattr(self.shipped, k) for k in CONCIERGE_LAUNCH})
        if pinned == self.config:
            return self
        runtime = Runtime(pinned, self.source, self.icon, self.origins)
        runtime.shipped = self.shipped
        return runtime

    def box_at(self, lines: list[str]) -> int | None | Unfinished:
        """The line the input box starts on, while it shows at the bottom; TIMED_OUT when that is not known."""
        span = self._box_span(lines)
        return span if span is None or span is TIMED_OUT else span[0]

    def _box_span(self, lines: list[str]) -> tuple[int, int] | None | Unfinished:
        """The first and the last line of the `prompt` match, while the box shows at the bottom."""
        shown = max(len(lines) - self.config.prompt_last_lines, 0)
        found = self.prompt.search("\n".join(lines[shown:])) if self.prompt else None
        if found is None or found is TIMED_OUT:
            return found
        first = shown + found.string.count("\n", 0, found.start())
        last = first + found.group().count("\n")
        if self.footer_guard and self._footer_under_box(lines[last + 1 :]):
            return None  # a cursor row between two rules of a dialog, with the dialog's footer under it
        return first, last

    def dialog_lines(
        self, lines: list[str], box: int | None | Unfinished, with_frame: bool = False
    ) -> list[str] | None:
        """Where a dialog can be: the whole screen while no input box shows at the bottom; else only the panel
        framed right above the box (`panel_rule`), or nowhere (None). Nowhere too while it is not known
        whether the box shows: the words of a dialog quoted above it would be taken for one. `with_frame` keeps
        the panel's frame line (a menu's width, which tells a split word in a wrapped label, is read off it).
        Never the conversation above the box: a past prompt echoed there ("❯ " and its wrapped lines,
        indented) lines up like a list of choices."""
        if box is TIMED_OUT:
            return None
        top = self._panel_top(lines, box)
        if box is None:
            # A tall draft can start above the prompt window. A composer match or timeout
            # rules out reading the draft as a dialog, even on a fresh approval capture.
            return self._unframed_dialog(lines)
        return lines[top + (0 if with_frame else 1) : box] if top is not None else None

    def _unframed_dialog(self, lines: list[str]) -> list[str] | None:
        if self.submit_box is None:
            return lines
        if self._submit_match(lines) is not None:  # includes timeout
            return None
        if self.prompt_start is None:
            return lines
        # A quoted cursor can break the submit grammar, or the opener can be above
        # its window. Look for prompt evidence throughout the visible capture.
        prompt = self.prompt_start.search("\n".join(lines))
        if prompt is None:
            return lines
        if prompt is TIMED_OUT:
            return None
        if self.footer_guard:
            end = prompt.string.count("\n", 0, prompt.end())
            if self._footer_under_box(lines[end + 1 :]):
                return lines  # a cursor row between two rules of a dialog, the dialog's footer under it
        # Only consider a new block after separate flush-left output. A footer
        # below a draft must never make its quoted choices eligible again.
        menu = self.config.menu
        cursors = (menu.cursor, *menu.other_cursors)
        first = prompt.string.count("\n", 0, prompt.end())
        for i in range(len(lines) - 2, first, -1):
            line = lines[i]
            if not line or line[0].isspace() or line.startswith(cursors):
                continue
            if lines[i - 1].strip() or lines[i + 1].strip() or not any(c.isalnum() for c in line):
                continue
            tail = lines[i + 2 :]
            return tail if self.prompt_start.search("\n".join(tail)) is None else None
        return None

    def _panel_top(self, lines: list[str], box: int | None | Unfinished) -> int | None:
        """The rule line that frames the panel right above the input box, while the box shows."""
        if not isinstance(box, int) or self.panel_rule is None:
            return None
        rule = self.panel_rule
        return next(
            (i for i in range(box - 1, max(box - self.config.panel_lines, 0) - 1, -1) if rule.match(lines[i])), None
        )

    def classify(self, screen: str, now: datetime | None = None) -> Classification:
        """What the screen shows; `now` (aware; None: the clock) places a reset time the screen gives."""
        classification = self._classified(screen, now)
        classification.box_shown = None if self.prompt is None else not classification.box_missing
        return classification

    def _classified(self, screen: str, now: datetime | None) -> Classification:
        lines = [line.rstrip(" ") for line in screen.rstrip().splitlines()]
        span = self._box_span(lines)
        box = span if span is None or span is TIMED_OUT else span[0]
        under = lines[span[1] + 1 :] if isinstance(span, tuple) else None  # what shows below the box's opening
        framed_dialog = self.dialog_lines(lines, box)
        above = lines[:box] if isinstance(box, int) else lines
        missing = self.prompt is not None and not isinstance(box, int)
        slowest: tuple[str, float] | None = None
        for index, (rule, pattern) in enumerate(self.rules):
            if index == self.interaction_at and (live := self._interaction(screen, framed_dialog, missing)):
                return live
            if rule.replaces_prompt and box is not None:
                continue
            if rule.below_prompt:
                dialog = under[-rule.last_lines :] if under is not None and rule.last_lines else under
            else:
                dialog = framed_dialog
            seen = above if rule.above_prompt else dialog if rule.state in APPROVABLE_STATES else lines
            if seen is None:
                continue
            started = time.perf_counter()
            window = seen[-rule.last_lines :] if rule.last_lines else seen
            found = pattern.search("\n".join(window))
            took = time.perf_counter() - started
            if slowest is None or took > slowest[1]:
                slowest = (rule.name, took)
            if found:
                # Choices only for a rule that asks something: an error, idle or busy screen carries none.
                inline_above = rule.state in APPROVABLE_STATES and rule.above_prompt
                reads_menu = (
                    rule.state in APPROVABLE_STATES and not rule.takes_text and rule.kind != PANEL and not inline_above
                )
                menu = None
                if reads_menu:
                    if self.config.menu.rule_only:
                        rows = found.groupdict().get("choices")
                        if rows and dialog is not None:
                            menu = self._captured_menu(dialog, rows.splitlines(), rule.choice_lines)
                            if menu is None:
                                continue
                    else:
                        menu = self.parse_menu(screen, rule.menu_notes, rule.choice_lines)
                        if menu is None and rule.choice_lines > 1:
                            continue  # its choices, as it says they look, are not all there
                resets_at = self._resets_at(rule, found.group(), now)
                if rule.state in APPROVABLE_STATES and (dialog is not None or inline_above):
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
                            box_missing=missing,
                        )
                    # A panel is read with the rule that frames it, as a dialog that took the whole screen is.
                    if inline_above:
                        framed = window
                    else:
                        top = None if rule.below_prompt else self._panel_top(lines, box)
                        framed = lines[top:box] if top is not None and isinstance(box, int) else (dialog or window)
                    if self.config.menu.rule_only and menu is not None:
                        framed = found.group().splitlines()
                    tool, detail = self.context_of(framed, self.details.get(rule.name))
                    sender = None
                    sender_lines = dialog if dialog is not None else window
                    if (said := self.senders.get(rule.name)) and (who := said.search("\n".join(sender_lines))):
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
                        resets_at=resets_at,
                        above_prompt=inline_above,
                    )
                detail = None
                if rule.state == AgentState.ERROR and rule.name in self.details:  # what the error says, its own way
                    detail = self.context_of(found.group().splitlines(), self.details[rule.name])[1]
                outcome = Classification(
                    rule.state,
                    rule.name,
                    menu,
                    slowest,
                    detail=detail,
                    kind=rule.kind,
                    box_missing=missing,
                    resets_at=resets_at,
                )
                return self._stopped(outcome, above if isinstance(box, int) else None)
        if self.interaction_at >= len(self.rules) and (live := self._interaction(screen, framed_dialog, missing)):
            return live
        found_none = Classification(self.config.default_state, None, None, slowest, box_missing=missing)
        return self._stopped(found_none, above if isinstance(box, int) else None)

    def _stopped(self, found: Classification, above: list[str] | None) -> Classification:
        """`found`, or idle with `ends_turn` when the last thing above the box says the turn was stopped. Only over a
        screen that reads idle or as nothing: a busy hint, an error or a dialog stands."""
        if (
            self.stopped_turn is None
            or above is None
            or found.kind is not None
            or found.state not in (AgentState.IDLE, AgentState.UNKNOWN)
            or not self.stopped_turn.search("\n".join(above))
        ):
            return found
        return replace(found, state=AgentState.IDLE, rule=found.rule or "stopped-turn", ends_turn=True)

    def _interaction(self, screen: str, dialog: list[str] | None, missing: bool) -> Classification | None:
        """A live interaction area where a dialog can be (`[interaction]`), tried after every rule that asks
        something: a footer of key hints at the bottom, or the lowest cursor on a list of choices that ends at the
        bottom. The agent waits on the owner then, whether or not its choices can all be read (`options` may be
        empty: the app says so and offers the terminal)."""
        if not self.interaction.declared or not dialog:
            return None
        shown = left_of_preview(dialog)
        menu = self._live_menu(shown)
        # Choices come only from the live block: with a footer alone, a list above it may be an older one, and
        # approving would press keys for it. Then none are read and the owner answers in the terminal.
        if menu is None and self.interaction.footer_line(shown) is None:
            return None
        return Classification(
            AgentState.NEEDS_ANSWER,
            INTERACTION_RULE,
            menu,
            detail=self._title(dialog),
            kind=DIALOG,
            box_missing=missing,
        )

    def _live_menu(self, lines: list[str]) -> Menu | None:
        """The list under the lowest cursor, when its cursor line is a choice (numbered, or with a checkbox), it
        has another choice in its column, and it ends at the bottom (`Interaction.ends_at_bottom`): a list quoted
        in a reply or in tool output, with more output under it, is none."""
        for cursor in (self.config.menu.cursor, *self.config.menu.other_cursors):
            at = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].lstrip().startswith(cursor)), None)
            if at is None:
                continue
            text = lines[at].lstrip()[len(cursor) :].strip()
            if not (_NUMBERED.match(text) or self._checkbox(text) is not None):
                return None
            menu = self._menu_at(lines, at, cursor)
            if menu is None or len(menu.options) < 2 or not self.interaction.ends_at_bottom(lines, menu.end):
                return None
            return menu
        return None

    def _footer_under_box(self, after: list[str]) -> bool:
        """A footer among the lines after an input box's match: a dialog's cursor row, not the box. Logged once per
        runtime with the footer's keys alone (no screen text), so a status-bar hint not yet in `not_footer` or
        `chrome` shows in the log, not as a prompt that never ends."""
        footer = self.interaction.held_footer(after)
        if footer is None:
            return False
        if not self._footer_guard_logged:
            self._footer_guard_logged = True
            keys = ", ".join(self.interaction.keys_of(footer))
            logger.info("runtime %s: footer under the box, read as a dialog: %s", self.name, keys)
        return True

    def _title(self, dialog: list[str]) -> str | None:
        """A dialog's first line under its top rule (`panel_rule`), as the dialog rules say it."""
        if self.panel_rule is None:
            return None
        for i, line in enumerate(dialog[:-1]):
            found = self.panel_rule.match(line)
            if found is not None and found is not TIMED_OUT:
                title = next((rest.strip() for rest in dialog[i + 1 :] if rest.strip()), None)
                return title[:200] if title else None
        return None

    def _resets_at(self, rule: RuleConfig, text: str, now: datetime | None) -> datetime | None:
        """When the limit the rule's screen shows lifts (`resets`), from the text it matched."""
        pattern = self.resets.get(rule.name)
        found = pattern.search(text) if pattern is not None else None
        if found is None or found is TIMED_OUT:
            return None
        said = found.groupdict().get("at") or (found.group(1) if found.re.groups else found.group())
        if now is None:  # this machine's local time, its daylight saving time included
            return reset_time(said or "", rule.resets_formats, datetime.now().astimezone())
        return reset_time(said or "", rule.resets_formats, now, now.tzinfo)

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
        raw = ansi.rstrip().splitlines()
        plain_lines = [ANSI.sub("", line) for line in raw]
        box = self.box_at(plain_lines)
        if not isinstance(box, int):
            return None
        for i in range(box, min(len(raw), box + self.config.prompt_last_lines)):
            found = self.suggestion_line.match(plain_lines[i])
            if not found or not (style := self.suggestion_style.search(raw[i])):
                continue
            text = found.group(1).strip()
            if "faint" in style.groupdict():
                if self.submit_box is not None:
                    matched = self._typed_match(plain_lines)
                    if matched is None or matched[1] != i or matched[0].strip() != text:
                        return None
                if not self._hint(style, text):
                    return None
            return text or None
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

    def _hint(self, style: re.Match[str], typed: str) -> bool:
        """A rule with a named 'faint' group checks the attributes of its span. Another
        branch may match a literal hint. Neither can hide more lines or a pasted image."""
        if "\n" in typed.rstrip():
            return False
        if self.submit_image and self.submit_image.search(typed) is not None:
            return False
        span = style.group("faint")
        return span is None or is_faint(span)

    def _submit_match(self, lines: list[str]) -> Found:
        if self.config.submit is None or self.submit_box is None:
            return None
        found = self.submit_box.search("\n".join(lines[-self.config.submit.last_lines :]))
        if found is None or found is TIMED_OUT or not self.footer_guard:
            return found
        # What follows the box's closing rule: a dialog's footer there makes it a cursor row of the dialog.
        after = found.string[found.end(1) :].split("\n")[2:] if found.re.groups else []
        return None if self._footer_under_box(after) else found

    def _typed_match(self, lines: list[str]) -> tuple[str, int] | None:
        """What is typed in the input box (`SubmitConfig.box`, group 1) and the index of its first line in `lines`;
        None when the box does not show, or that is not known."""
        return self._typed_of(lines, self._submit_match(lines))

    def _typed_of(self, lines: list[str], found: Found) -> tuple[str, int] | None:
        """`_typed_match` from the box's match on `lines`."""
        if found is None or found is TIMED_OUT or self.config.submit is None:
            return None
        offset = max(0, len(lines) - self.config.submit.last_lines)
        pos = found.start(1) if found.start(1) >= 0 else found.start()
        at = offset + found.string.count("\n", 0, pos)
        return found.group(1) or "", at

    def _status_window(
        self, lines: list[str], box: int | None | Unfinished, cfg: BackgroundTasksConfig, *, below_only: bool = False
    ) -> list[str]:
        """Lines around the bottom status area (excluding the user's input box itself) for background tasks."""
        if box is TIMED_OUT:
            return []
        if isinstance(box, int):
            above = lines[max(0, box - cfg.above_prompt_lines) : box] if cfg.above_prompt_lines else []
            below = self._below_box(lines, box)
            return below if below_only else [*above, *below]
        return [] if below_only or cfg.require_prompt else lines[-cfg.last_lines :]

    @staticmethod
    def _below_box(lines: list[str], box: int) -> list[str]:
        """The lines under the input box that starts at `box`."""
        # If the prompt box is framed by horizontal rules (`─{8,}`), start below its closing rule; else
        # skip only the prompt cursor line itself (e.g. Codex's `› ` composer line).
        if len(lines[box]) >= 8 and set(lines[box].strip()) <= {"─", "━", "╌"}:
            close = next(
                (
                    i
                    for i in range(box + 1, len(lines))
                    if len(lines[i].strip()) >= 8 and set(lines[i].strip()) <= {"─", "━", "╌"}
                ),
                len(lines),  # incomplete redraw: never scan a wrapped draft
            )
            return lines[close + 1 :]
        return lines[box + 1 :]

    def model_shown_of(self, screen: str) -> ModelShown | None:
        """The model and effort shown around the input box; None while the box does not show."""
        if self.model_reader is None:
            return None
        lines = screen.rstrip().splitlines()
        box = self.box_at(lines)
        return self.model_reader.read(lines[:box], self._below_box(lines, box)) if isinstance(box, int) else None

    def footer_status(self, screen: str) -> tuple[str | None, str | None]:
        """The goal and timer count below a visible prompt. Exclude even nearby conversation text."""
        cfg = self.config.background_tasks
        if not cfg or not (self.goal_status or self.timer_status):
            return None, None
        lines = screen.rstrip().splitlines()
        footer = self._status_window(lines, self.box_at(lines), cfg, below_only=True)[-cfg.last_lines :]

        def label(pattern: ScreenPattern | None) -> str | None:
            if pattern:
                for line in footer:
                    if match := pattern.search(line):
                        raw = (match.group(1) if match.lastindex else match.group()) or ""
                        if text := " ".join(raw.split()):
                            return text[:512]
            return None

        return label(self.goal_status), label(self.timer_status)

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

    def typed_in(self, screen: str) -> str | None:
        """What is typed in the input box at the bottom (`SubmitConfig.box`, group 1); None when the box does not
        show, or that is not known."""
        matched = self._typed_match(screen.rstrip().splitlines())
        return None if matched is None else matched[0]

    def typed_text(self, ansi: str, cursor: tuple[int, int] | None = None) -> str | None:
        """What is typed in the input box, read on a capture with colours: "" when it holds nothing, or only a
        placeholder or a suggestion (`SubmitConfig.placeholder`, or `ghost` with tmux's `cursor` (x, y) on the
        capture); None when no box shows."""
        raw = ansi.rstrip().splitlines()
        plain = [ANSI.sub("", line) for line in raw]
        while plain and not plain[-1].strip():
            plain.pop()
        found = self._submit_match(plain)
        matched = self._typed_of(plain, found)
        if matched is None:
            return None
        typed, at = matched
        if not typed.strip():
            return ""
        if self.submit_placeholder and (style := self.submit_placeholder.search(raw[at])):
            if "faint" not in style.groupdict() or self._hint(style, typed):
                return ""
        ghost = self.config.submit.ghost if self.config.submit else None
        if ghost is not None and found is not None and found is not TIMED_OUT:
            if self.submit_image and self.submit_image.search(typed) is not None:
                return typed  # a picture pasted in is never a ghost
            span = self._box_text_span(plain, found)
            if ghost_only(ghost, raw, *span, cursor):
                return ""
        return typed

    def _box_text_span(self, lines: list[str], found: re.Match[str]) -> tuple[int, int, int]:
        """Where `SubmitConfig.box`'s group 1 lies in `lines`: its first line, its first character in that line,
        its last line."""
        offset = max(0, len(lines) - self.config.submit.last_lines) if self.config.submit else 0
        begin = found.start(1) if found.start(1) >= 0 else found.start()
        end = found.end(1) if found.end(1) >= 0 else begin
        first = offset + found.string.count("\n", 0, begin)
        start = begin - (found.string.rfind("\n", 0, begin) + 1)
        last = offset + found.string.count("\n", 0, max(begin, end - 1)) if end > begin else first
        return first, start, last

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

    def _captured_menu(self, dialog: list[str], rows: list[str], choice_lines: int = 1) -> Menu | None:
        """A complete list from the matched dialog, each choice `choice_lines` lines (its label, then its
        description). A redraw can leave two highlights, duplicate numbers or a missing row. Never navigate a
        partial list."""
        cursor = self.config.menu.cursor
        # Verify the captured choice block itself has a single highlight; past user messages above the
        # dialog (e.g. Antigravity's `> prompt`) also start with `>` and must not suppress an active dialog.
        if sum(row.lstrip().startswith(cursor) for row in rows) != 1:
            return None
        if choice_lines > 1:
            if choice_lines == 2 and len(rows) % choice_lines == 1:
                rows = [*rows, ""]
            if len(rows) % choice_lines:
                return None
            labels = rows[::choice_lines]
            highlighted = [i for i, row in enumerate(labels) if row.lstrip().startswith(cursor)]
            if len(highlighted) != 1 or len(labels) < 2:
                return None
            menu = self._menu_at(labels, highlighted[0], cursor)
            if menu is None or len(menu.options) != len(labels):
                return None
            if any(o.key != str(i) or not o.label for i, o in enumerate(menu.options, 1)):
                return None
            return _described(menu, rows, choice_lines)
        highlighted = [i for i, row in enumerate(rows) if row.lstrip().startswith(cursor)]
        if len(highlighted) != 1 or len(rows) < 2:
            return None
        menu = self._menu_at(rows, highlighted[0], cursor)
        if menu is None or len(menu.options) < 2:
            return None
        choice_starts = sum(1 for row in rows if row.lstrip().startswith(cursor) or bool(_NUMBERED.match(row.lstrip())))
        if len(menu.options) != choice_starts:
            return None
        if any(o.key != str(i) or not o.label for i, o in enumerate(menu.options, 1)):
            return None
        return menu

    def parse_menu(self, screen: str, notes: bool = False, choice_lines: int = 1) -> Menu | None:
        """The lowest block of 2+ choices around a cursor line. A lone cursor line is the prompt input. With
        `notes` (a rule's `menu_notes`: a list of settings), a line without a value is a note, not a choice. With
        `choice_lines` (a rule's), every so many lines of the block are one choice: its label, then its
        description, all in one column; None unless the block is whole such choices, the cursor on a label."""
        if self.config.menu.rule_only:
            return None
        shown = screen.rstrip().splitlines()
        where = self.dialog_lines(shown, self.box_at(shown), with_frame=True)
        return self._parse_menu_lines(where, notes, choice_lines) if where is not None else None

    def _parse_menu_lines(self, dialog: list[str], notes: bool = False, choice_lines: int = 1) -> Menu | None:
        lines = left_of_preview(dialog[-self.config.menu.search_last_lines :])
        for cursor in (self.config.menu.cursor, *self.config.menu.other_cursors):
            for at in range(len(lines) - 1, -1, -1):
                if lines[at].lstrip().startswith(cursor):
                    menu = self._menu_at(lines, at, cursor, notes)
                    if menu is not None and choice_lines > 1:
                        return _paired(menu, choice_lines)
                    if menu is not None and len(menu.options) >= 2:
                        return menu
        return None

    def _menu_at(self, lines: list[str], at: int, cursor: str, notes: bool = False) -> Menu | None:
        cursor_line = lines[at]
        if not cursor_line.lstrip()[len(cursor) :].strip():
            return None
        column = len(cursor_line) - len(cursor_line.lstrip()) + len(cursor)
        column += len(cursor_line[column:]) - len(cursor_line[column:].lstrip())  # text start
        if cursor_line[column:].startswith(CHOSEN):  # "❯ ✔ Dark mode": the others line up with "Dark"
            rest = cursor_line[column + len(CHOSEN) :]
            column += len(CHOSEN) + len(rest) - len(rest.lstrip())

        numbered_menu = bool(_NUMBERED.match(cursor_line.lstrip()[len(cursor) :].strip()))
        # The cursor on a list's action row ("  ❯ Submit" under "  [✔] docs") sits in the checkboxes' column:
        # the list's column is the cursor's, and that row one of its choices.
        action_at = None
        indent = len(cursor_line) - len(cursor_line.lstrip())
        above = lines[at - 1] if at > 0 else ""
        if (
            self._checkbox(cursor_line[column:]) is None
            and not above[:indent].strip()
            and self._checkbox(above[indent:]) is not None
        ):
            action_at, column = at, indent

        cursors = (self.config.menu.cursor, *self.config.menu.other_cursors)
        screen_width = max((_display_width(line.rstrip()) for line in lines), default=0)

        def base_kind(line: str) -> str | None:
            """ "choice" (text starts exactly at `column`), "more" (a wrapped label or a choice's description,
            indented deeper), "gap" (a blank line between numbered choices, as Codex spaces them)."""
            head, body = line[:column], line[column:]
            if not line.strip():
                return "gap" if numbered_menu else None
            if numbered_menu and _RULE_LINE.match(line):
                return "rule"  # a rule between numbered choices ("Chat about this" under its own)
            if not body.strip() or head.replace(cursor, "").replace(CHOSEN, "").strip():
                return None
            if self._not_a_choice(body.strip()):  # a scroll hint, a search field: the list ends there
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
        while kind_at(first) in ("more", "wrap", "gap", "rule"):  # a block cannot start with a continuation
            first += 1
        last = at
        while last + 1 < len(lines) and kind_at(last + 1) is not None:
            last += 1
        while kind_at(last) in ("gap", "rule"):
            last -= 1
        spaced = any(kind_at(i) == "gap" for i in range(first, last + 1))
        block = range(first, last + 1)
        dropped = _notes(lines, block, at, column, lambda i: kind_at(i) == "choice") if notes else set()

        # TUIs wrap at spaces and split a word only when it is longer than a whole line (long paths). So a
        # continuation joins without a space only after a full-width line that is one unbroken token. The
        # width comes from lines outside the menu: real screens have a full-width separator above it. In a
        # menu spaced by blank lines the deeper lines are each choice's description.
        outside = [line.rstrip() for j, line in enumerate(lines) if not first <= j <= last]
        width = max((len(line) for line in outside), default=0)
        # A menu wraps its text short of the screen's edge (its indent, its frame): a line wrapped there is about as
        # wide as the widest line of the block, and most of the screen.
        cells = max((_cells(lines[j].rstrip()) for j in range(first, last + 1)), default=0)
        screen_cells = max((_cells(line) for line in outside), default=0)
        wrap_width = width
        if not numbered_menu:
            block_lengths = [len(lines[j].rstrip()) for j in range(first, last + 1)]
            peak = max(block_lengths, default=0)
            if peak >= 75 and sum(length >= peak - 15 for length in block_lengths) >= 2:
                wrap_width = min(width, peak) if width >= 40 else peak
        labels: list[str] = []
        cursor_index = 0
        label_at: int | None = None  # where the label of the last choice starts, after its checkbox
        # A list's action row comes after all its checkbox rows: a shallower line above one is a wrapped label.
        boxed = [i for i in range(first, last + 1) if i != action_at and self._boxed(lines[i][column:]) is not None]
        last_box = max(boxed, default=last + 1)
        for i in range(first, last + 1):
            k = kind_at(i)
            if k in ("gap", "rule") or i in dropped:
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
            if i == action_at:
                text = text[len(cursor) :].strip()
            deeper = len(lines[i]) - len(lines[i].lstrip())
            if (
                k == "more"
                and label_at is not None
                and i > last_box
                and deeper < label_at
                and self._checkbox(text) is None
            ):
                labels.append(text)  # the list's action row, not a wrapped label
                label_at = None
                continue
            if k == "more" and labels:
                previous = lines[i - 1]
                one_token = " " not in previous.strip()
                # Wide (CJK) text wraps between any two characters, with no space to put back.
                cut = (one_token and abs(len(previous.rstrip()) - width) <= 1) or (
                    _wide(labels[-1][-1:], text[:1])
                    and _cells(previous.rstrip()) >= max(cells - 2, screen_cells * 3 // 5)
                )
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
            box = self._boxed(lines[i][column:]) if i != action_at else None
            label_at = None if box is None else column + box
            labels.append(text)
        options = []
        for position, label in enumerate(labels, 1):
            numbered = _NUMBERED.match(label)
            key, text = (numbered.group(1), numbered.group(2)) if numbered else (str(position), label)
            options.append(Option(key=key, label=text.strip()))
        return Menu(options=options, cursor=cursor_index, end=last)

    def _boxed(self, text: str) -> int | None:
        """Where the label of a choice with a checkbox starts in `text` (after its number, "4. [ ] …"); None
        without a checkbox. A deeper line under such a list that starts before that is the list's own row."""
        numbered = _NUMBER_HEAD.match(text)
        head = numbered.end() if numbered else 0
        box = self._checkbox(text[head:])
        return None if box is None else head + box

    def _checkbox(self, text: str) -> int | None:
        """The length of the checkbox `text` starts with (`MenuConfig.checkboxes`); None without one."""
        for pattern in self.checkboxes:
            found = pattern.match(text)
            if found is not None and found is not TIMED_OUT and found.end() > 0:
                return found.end()
        return None

    def _not_a_choice(self, text: str) -> bool:
        for pattern in self.not_choices:
            found = pattern.search(text)
            if found is not None and found is not TIMED_OUT:
                return True
        return False

    def holds_input(self, rule: str | None) -> bool:
        """Whether text sent while the dialog `rule` matched shows waits for it to close."""
        return self.config.hold_dialog_input or any(
            r.hold_input or r.dismiss_on_input for r in self.config.rules if r.name == rule
        )

    def has_own_deny(self, rule: str | None) -> bool:
        return any(r.deny is not None for r in self.config.rules if r.name == rule)

    def deny_keys(self, rule: str | None) -> list[Step]:
        """The keys that say no to the dialog `rule` matched: its own (`deny`), else the runtime's."""
        own = next((r.deny for r in self.config.rules if r.name == rule), None)
        return own if own is not None else self.config.deny.send

    def open_keys(self, rule: str | None) -> list[Step]:
        """The keys that open a collapsed prompt (`above_prompt` + `open`) before answering or dismissing it."""
        return next((r.open for r in self.config.rules if r.name == rule), [])

    @property
    def panel_close(self) -> list[Step]:
        """The keys that close the agent's own panel (`[panel] close`, else its deny keys)."""
        return self.config.panel.close if self.config.panel.close is not None else self.config.deny.send

    def trusts_repository(self, rule: str, text: str) -> bool:
        """Whether answering this trust dialog (`rule`, on `text`) trusts the folder's whole repository: what its
        `scope_repository` says, and when that cannot be told (no pattern, the search ran out of time), it does."""
        scope = self.repository_scopes.get(rule)
        if scope is None:
            return True
        found = scope.search(text)
        return found is TIMED_OUT or found is not None

    def choose_option(self, state: AgentState, options: list[Option]) -> str | None:
        """A state listed under [approve.prefer] uses only its own patterns (an empty list means a
        person always decides); other states fall back to [approve].default, but a trust prompt never: unless
        a runtime lists choices for it, trusting is never recommended or picked (the owner's own decision)."""
        if state not in self.prefer and state == AgentState.NEEDS_TRUST:
            return None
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


def _described(menu: Menu, rows: list[str], choice_lines: int) -> Menu:
    """`menu`, read off every `choice_lines`-th of `rows`, each option's label with the rows under it joined."""
    options = []
    for n, option in enumerate(menu.options):
        said = [r.strip() for r in rows[n * choice_lines + 1 : (n + 1) * choice_lines] if r.strip()]
        options.append(Option(key=option.key, label=" · ".join([option.label, *said])))
    return Menu(options=options, cursor=menu.cursor)


def _paired(menu: Menu, choice_lines: int) -> Menu | None:
    """A menu whose every `choice_lines` options are one choice (its label, then its description, read as
    options of their own because they share its column): None unless they come whole and the cursor is on a label."""
    if len(menu.options) % choice_lines or menu.cursor % choice_lines or len(menu.options) < 2 * choice_lines:
        return None
    options: list[Option] = []
    for start in range(0, len(menu.options), choice_lines):
        group = menu.options[start : start + choice_lines]
        options.append(Option(key=str(len(options) + 1), label=" · ".join(o.label for o in group)))
    return Menu(options=options, cursor=menu.cursor // choice_lines)


def inherited_fields() -> list[str]:
    """The RuntimeConfig fields an override leaving them out takes from the shipped file (`Shipped`)."""
    return [name for name, info in RuntimeConfig.model_fields.items() if SHIPPED in info.metadata]


def _warn_replaced(shipped: RuntimeConfig, data: dict[str, object], file: str) -> None:
    """One warning, as the owner's `file` replaces a shipped runtime: it no longer gets the shipped file's
    updates, and what it leaves out that is not inherited (`Shipped`) is gone: those fields, and the shipped
    rules it does not name."""
    inherited = set(inherited_fields())
    left_out = [
        name
        for name, info in RuntimeConfig.model_fields.items()
        if name not in inherited and name not in data
        and getattr(shipped, name) != info.get_default(call_default_factory=True)
    ]  # fmt: skip
    if "rules" in data and isinstance(rules := data["rules"], list):
        named = {rule.name for rule in rules if isinstance(rule, RuleConfig)}
        missing = [rule.name for rule in shipped.rules if rule.name not in named]
    else:
        missing = []
    parts = [f"{file} replaces the shipped runtime {shipped.name}: it no longer gets the shipped file's updates"]
    if left_out:
        parts.append(f"left out, so off or default: {', '.join(left_out)}")
    if missing:
        parts.append(f"shipped rules it lacks: {', '.join(missing)}")
    logger.warning("; ".join(parts))


def checked_rule(rule: object) -> RuleConfig:
    """A rule of a runtime file as the runtime keeps it, its patterns compiled; ValueError when it cannot be."""
    parsed = RuleConfig.model_validate(rule)
    ScreenPattern(parsed.name, parsed.pattern, DOTALL)
    if parsed.sender:
        ScreenPattern(parsed.name, parsed.sender, MULTILINE)
    for pattern in parsed.detail or []:
        ScreenPattern(parsed.name, pattern)
    if parsed.resets:
        ScreenPattern(parsed.name, parsed.resets, MULTILINE)
    return parsed


def without_bad_ghost(submit: dict[str, Any], file: str, shipped: object = None) -> None:
    """A `[submit.ghost]` that fails its checks goes alone, logged: the box is still checked, with the `shipped`
    ghost (an overlay's), else ghost text counting as typed (as with no `ghost`)."""
    ghost = submit.get("ghost")
    if ghost is None:
        return
    try:
        GhostConfig.model_validate(ghost)
    except ValueError:
        logger.error("ignoring [submit.ghost] in runtime file %s: it does not pass its checks", file)
        if shipped is None:
            del submit["ghost"]
        else:
            submit["ghost"] = copy.deepcopy(shipped)


def check_submit(table: object) -> None:
    """ValueError unless `[submit]` can be used, its patterns compiled."""
    said = SubmitConfig.model_validate(table)
    ScreenPattern("submit.box", said.box, MULTILINE)
    for field_name, extra in (("image", said.image), ("placeholder", said.placeholder)):
        if extra:
            ScreenPattern(f"submit.{field_name}", extra)


def without_needs_trust(data: dict[str, Any], file: str) -> None:
    """S1: a trust dialog is never auto-approved, whatever a runtime file says (overlay or replace)."""
    states = data.get("auto_approve_states")
    if isinstance(states, list) and AgentState.NEEDS_TRUST in states:
        logger.error(
            "ignoring needs_trust in auto_approve_states in runtime file %s: a trust dialog is never auto-approved",
            file,
        )
        data["auto_approve_states"] = [s for s in states if s != AgentState.NEEDS_TRUST]


def replaced_runtime(
    data: dict[str, Any],
    directory: Path | resources.abc.Traversable,
    file: str,
    source: str,
    default: "Runtime | None",
    *,
    today: bool = False,
) -> "Runtime":
    """A runtime file read whole: a new runtime, a shipped one, or an owner's file that replaces a shipped runtime
    (`replace = true`: only `Shipped` fields come from `default` when it leaves them out). `today`: as releases
    before overlays read it (the migration guard's other side): no S1, no warning. ValueError when the file cannot
    be used at all."""
    rules = data.get("rules")
    if isinstance(rules, list):
        kept = []
        for i, rule in enumerate(rules, 1):
            try:
                kept.append(checked_rule(rule))
            except ValueError:
                logger.error("ignoring invalid rule %d in runtime file %s", i, file)
        data["rules"] = kept
    if isinstance(submit := data.get("submit"), dict):
        without_bad_ghost(submit, file)
        try:
            check_submit(submit)
        except ValueError:
            logger.error("ignoring [submit] in runtime file %s: typed messages are not checked", file)
            data["submit"] = None  # off, not the shipped one: the owner's file meant something else
    if isinstance(stop := data.get("stop"), dict):
        try:
            StopConfig.model_validate(stop)
        except ValueError:
            logger.error("ignoring [stop] in runtime file %s: no escalation when its pane closes", file)
            data["stop"] = None  # off, not the shipped one: the owner's file meant something else
    if "usage" in data:  # a bad entry goes alone, logged; a bad table turns usage off for this runtime
        data["usage"] = checked_usage(data["usage"], file)
    if "server" in data:
        try:
            ServerConfig.model_validate(data["server"])
        except ValueError:
            logger.error("ignoring [server] in runtime file %s: its panes run unlinked", file)
            data["server"] = None  # unlinked, not the shipped one: the owner's file meant something else
    if "label" in data and not (isinstance(data["label"], str) and len(data["label"]) <= LABEL_CHARS):
        logger.error("ignoring label in runtime file %s: up to %d characters of text", file, LABEL_CHARS)
        data["label"] = None  # its name, not the shipped label: the owner's file meant something else
    if not today:
        without_needs_trust(data, file)
    # Its own mark, read beside it (a bad one is no mark, not the shipped one); else the shipped file's.
    icon = read_icon(directory, data["icon"], file) if "icon" in data else None
    if "icon" in data and icon is None:
        data["icon"] = None
    elif "icon" not in data and default is not None:
        icon = default.icon
    if default is not None:
        if not today:
            _warn_replaced(default.config, data, file)
        if "concierge" in data:
            from muxtower.runtimes.overlay_checks import pinned_concierge  # noqa: PLC0415 - overlay imports this module

            data["concierge"] = pinned_concierge(data["concierge"], data.get("hooks"), default.config, file)
        for name in inherited_fields():
            data.setdefault(name, getattr(default.config, name))
    config = _checked_launch(_checked_choice_lines(RuntimeConfig.model_validate(data), file), file)
    if (
        default is None
        and source == "user"
        and config.concierge
        and not within_own_host_tools(config.concierge.allowed_tools)
    ):
        logger.error(
            "ignoring [concierge] in runtime file %s: a runtime of your own may let it use only %s",
            file, ", ".join(sorted(OWN_HOST_TOOLS)),
        )  # fmt: skip
        config = config.model_copy(update={"concierge": None})
    runtime = Runtime(config, f"{source}:{file}", icon)
    if default is not None:
        runtime.shipped = default.config
    return runtime


def _read_dir(directory: Path | resources.abc.Traversable) -> list[tuple[str, dict[str, Any]]]:
    """Each TOML file of `directory`, in file-name order, parsed; one that does not parse is left out, logged."""
    files: list[tuple[str, dict[str, Any]]] = []
    if not directory.is_dir():
        return files
    for entry in sorted(directory.iterdir(), key=lambda e: e.name):
        if not entry.name.endswith(".toml"):
            continue
        try:
            files.append((entry.name, tomllib.loads(entry.read_text())))
        except ValueError as exc:
            logger.error("ignoring runtime file %s: %s", entry.name, exc)
    return files


def _one_per_name(files: list[tuple[str, dict[str, Any]]]) -> list[tuple[str, dict[str, Any]]]:
    """The last file in name order for each runtime name, as before; each other one refused, logged (D9)."""
    last = {data["name"]: file for file, data in files if isinstance(data.get("name"), str)}
    kept = []
    for file, data in files:
        named = data.get("name")
        if isinstance(named, str) and last[named] != file:
            logger.error("ignoring runtime file %s: %s also names %s", file, last[named], named)
            continue
        kept.append((file, data))
    return kept


def _load_dir(
    directory: Path | resources.abc.Traversable,
    source: str,
    shipped: dict[str, Runtime] | None = None,
    shipped_data: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Runtime]:
    """The runtimes of `directory`. With `shipped` (the owner's folder), a file naming a shipped runtime overlays it
    (`runtimes/overlay.py`), unless it says `replace = true`."""
    from muxtower.runtimes.overlay import overlay_runtime  # noqa: PLC0415 - overlay imports this module

    found: dict[str, Runtime] = {}
    files = _read_dir(directory)
    for file, data in _one_per_name(files) if shipped is not None else files:
        try:
            named = data.get("name")
            default = shipped.get(named) if shipped and isinstance(named, str) else None
            if shipped is not None and default is None and "replace" in data:
                logger.error("ignoring replace in runtime file %s: it names no shipped runtime", file)
            if default is None:
                data.pop("replace", None)
                runtime = replaced_runtime(data, directory, file, source, None)
            elif data.get("replace") is True:
                data.pop("replace")
                runtime = replaced_runtime(data, directory, file, source, default)
            else:
                assert isinstance(named, str) and shipped_data is not None
                runtime = overlay_runtime(default, shipped_data[named], data, directory, file)
            found[runtime.name] = runtime
        except ValueError as exc:
            # A broken user file must not take the daemon down; log and keep the shipped default.
            logger.error("ignoring runtime file %s: %s", file, exc)
    return found


def merge_path(path: str) -> list[str]:
    """The keys of an `mcp_env_merge` path ("mcp", "a.b")."""
    return [part for part in path.split(".") if part]


def _checked_choice_lines(config: RuntimeConfig, file: str) -> RuntimeConfig:
    """`config` without a rule whose choices take several lines (`choice_lines`) where its menu names checkboxes:
    there a deeper line is a wrapped label and a shallower one the list's action row, which pairing a label with
    the line under it would read as its description. Each such rule is dropped, logged."""
    if not config.menu.checkboxes:
        return config
    kept = [r for r in config.rules if r.choice_lines == 1]
    if len(kept) == len(config.rules):
        return config
    for rule in config.rules:
        if rule.choice_lines != 1:
            said = (
                "choice_lines cannot be used with [menu] checkboxes "
                "(remove choice_lines from the rule or checkboxes from [menu])"
            )
            logger.error("ignoring rules %s in runtime file %s: %s", rule.name, file, said)
    return config.model_copy(update={"rules": kept})


def _checked_launch(config: RuntimeConfig, file: str) -> RuntimeConfig:
    """`config` without the launch entries it cannot use, each logged; the rest of the runtime stays. An
    `mcp_env` value named in `mcp_env_merge` must be a JSON object with an object on its merge path once
    `{mcp_url}` is filled in (else it could not be merged, and the owner's would be blamed): that variable goes.
    `prompt_args` must take the prompt: else none are given, and the prompt goes after `--`."""
    mcp_env, merge, prompt_args = dict(config.mcp_env), dict(config.mcp_env_merge), config.prompt_args
    for key, path in config.mcp_env_merge.items():
        try:
            value: object = json.loads(mcp_env.get(key, "").replace("{mcp_url}", "http://127.0.0.1/v1/mcp"))
        except ValueError:
            value = None
        for part in merge_path(path):
            value = value.get(part) if isinstance(value, dict) else None
        if not isinstance(value, dict):
            logger.error(
                "ignoring mcp_env %s in runtime file %s: not a JSON object with an object at %r", key, file, path
            )
            mcp_env.pop(key, None)
            merge.pop(key)
    if prompt_args and not any("{prompt}" in arg for arg in prompt_args):
        logger.error("ignoring prompt_args in runtime file %s: none of them holds {prompt}", file)
        prompt_args = []
    if not prompt_args:  # a first prompt still goes, after `--`, which its CLI may not read: said where it is given
        logger.warning(
            "runtime file %s says no prompt_args: a first prompt is passed as `-- <prompt>`, which %s may not read",
            file, config.binary,
        )  # fmt: skip
    trigger_mode = config.trigger_start_mode
    if trigger_mode is not None and trigger_mode not in (m.id for m in config.permission_modes):
        logger.error("ignoring trigger_start_mode in runtime file %s: not one of its permission_modes", file)
        trigger_mode = None
    summarizer = config.summarizer
    if summarizer is not None and summarizer not in SUMMARIZERS:
        logger.error("ignoring summarizer in runtime file %s: no such adapter (%s)", file, ", ".join(SUMMARIZERS))
        summarizer = None
    plugin = config.processes
    if plugin is not None and plugin not in PROCESS_PLUGINS:
        logger.error("ignoring processes in runtime file %s: no such plugin (%s)", file, ", ".join(PROCESS_PLUGINS))
        plugin = None
    transcript = config.transcript
    if transcript is not None and transcript not in TRANSCRIPT_FORMATS:
        logger.error("ignoring transcript in runtime file %s: no such format (%s)", file, ", ".join(TRANSCRIPT_FORMATS))
        transcript = None
    if plugin is not None and transcript is None:  # its panes are linked, but their transcripts read by a guess
        logger.warning("runtime file %s names processes but no transcript: its transcripts are told by name", file)
    server = config.server
    if server is not None and server.protocol not in LINKED_PROTOCOLS:
        logger.error("ignoring [server] in runtime file %s: no such protocol (%s)", file, ", ".join(LINKED_PROTOCOLS))
        server = None
    elif server is not None and not pins_loopback(LINKED_PROTOCOLS[server.protocol], server.args):
        flag = LINKED_PROTOCOLS[server.protocol].host_flag
        logger.error("ignoring [server] in runtime file %s: its args must give %s 127.0.0.1", file, flag)
        server = None
    elif server is not None and config.hooks:
        # A hook and a link would both write the one state a session keeps of its agent (`LiveSession.hook`).
        logger.error("ignoring [server] in runtime file %s: a runtime with hooks cannot also link", file)
        server = None
    continues = config.continues_remote_control
    if continues and not config.resume:  # the conversation's id would be typed in as a first prompt
        logger.error("ignoring continues_remote_control in runtime file %s: it has no resume arguments", file)
        continues = False
    from muxtower.hooks.harnesses import harness  # noqa: PLC0415 - the harnesses import this module

    harnessed = harness(config.hooks)
    concierge = checked_concierge(config.concierge, file, harnessed.guards if harnessed else frozenset())
    if (mcp_env, merge, prompt_args, trigger_mode, summarizer, plugin, transcript, continues, server, concierge) == (
        config.mcp_env, config.mcp_env_merge, config.prompt_args, config.trigger_start_mode, config.summarizer,
        config.processes, config.transcript, config.continues_remote_control, config.server, config.concierge,
    ):  # fmt: skip
        return config
    return config.model_copy(
        update={
            "mcp_env": mcp_env,
            "mcp_env_merge": merge,
            "prompt_args": prompt_args,
            "trigger_start_mode": trigger_mode,
            "summarizer": summarizer,
            "processes": plugin,
            "transcript": transcript,
            "continues_remote_control": continues,
            "server": server,
            "concierge": concierge,
        }
    )


def load_runtimes(
    user_dir: Path | None, marks_dir: Path | None = None, *, managed: dict[str, str] | None = None
) -> dict[str, Runtime]:
    """The shipped runtimes, then the owner's files in `user_dir` over them; then each mark in `marks_dir`
    (`<runtime>.svg`, `read_marks`) over the mark its runtime file gave."""
    defaults = resources.files("muxtower.runtimes") / "defaults"
    runtimes = _load_dir(defaults, "builtin")
    if user_dir is not None:
        shipped_data = {data["name"]: data for _, data in _read_dir(defaults) if isinstance(data.get("name"), str)}
        runtimes.update(_load_dir(user_dir, "user", runtimes, shipped_data))
    if marks_dir is not None:
        for name, icon in read_marks(marks_dir, set(runtimes)).items():
            # Downloads are display overrides. Keep the base shape in sessions and node hellos.
            if not managed or managed.get(name) != hashlib.sha256(icon.svg).hexdigest():
                runtimes[name].icon = icon
    return runtimes


@lru_cache
def builtin_spec(name: str) -> RuntimeConfig:
    entry = resources.files("muxtower.runtimes") / "defaults" / f"{name}.toml"
    return RuntimeConfig.model_validate(tomllib.loads(entry.read_text()))
