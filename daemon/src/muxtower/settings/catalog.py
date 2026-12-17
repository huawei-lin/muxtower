"""The settings the app may change: features only. What the daemon needs to start or what is secret
(host, port, public_url, proxies, CORS, pairing, tokens, provider keys, the hub link) is the config
file's alone, and is not listed here.

`now`: the running daemon reads it each time, so a change applies at once; `restart`: the services
that use it are built when the daemon starts, so a change applies then."""

from dataclasses import dataclass
from typing import Literal

from muxtower.settings.layout import GROUPS

Kind = Literal["choice", "bool", "number", "text", "args", "multiline", "per_runtime"]


@dataclass(frozen=True)
class Field:
    key: str  # dotted, as in the config file: `recovery.mode` is `[recovery] mode`
    section: str
    label: str
    kind: Kind
    applies: Literal["now", "restart"]
    help: str = ""
    # per_runtime: each runtime's own (its permission modes), not listed here; nor those the daemon gives
    # (`SettingsService.choices`: summaries.provider, the runtimes that summarize)
    choices: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()  # what the app shows for each choice, in order; none: the choices themselves
    # Where the app shows it (`layout.py`): its group, and whether under the group's "More" (rarely changed).
    # `section` above stays what an older app groups by, until the app reads the layout.
    group: str = ""
    more: bool = False
    # A choice one of whose values means off (`summaries.provider`: "off"): shown as a switch, and the choice
    # itself only while on; what turning it on picks is the daemon's to say (`SettingsService.switch_on`).
    switch_off: str | None = None
    switch_none: str = ""  # with switch_off: what the switch says while nothing here can turn it on
    # Settings that go back to their defaults when this one changes, unless given in the same change
    # (`concierge.runtime` clears the model: each runtime has its own default).
    clears: tuple[str, ...] = ()

    @property
    def hub_only(self) -> bool:
        """It acts only on the hub (triggers fire there; Live's spoken summaries and voice are its): a node
        neither shows nor takes it."""
        return self.key.startswith(HUB_ONLY)


RESTARTS = "Applies at once: the concierge starts again."
HUB_ONLY = (
    "notify.", "triggers.", "listen.", "tts.", "inbox.", "plan_usage.", "updates.", "fresh_start.", "sessions.steer",
)  # fmt: skip

FIELDS: tuple[Field, ...] = (
    Field("notify.agent_started", "Notifications", "Sessions started by an agent", "choice", "now",
          "Set as each one starts (its menu changes it later). When it needs me: an approval, a question, a plan, "
          "an error; its finished turns are marked read. Silent: no notification, turns marked read",
          ("needs", "all", "off"), ("When it needs me", "Like any session", "Silent"),
          group="notifications.agent_started"),
    Field("sessions.steer", "Messages", "Steer while working", "bool", "now",
          "Send messages into a running turn using each agent's steer shortcut (Claude Code: ctrl+x ctrl+s, "
          "Antigravity: alt+m, Codex: enter), falling back to normal send; off: queue until the current step "
          "finishes (Codex: tab)", group="sessions.new"),
    Field("recovery.mode", "After a restart", "Interrupted sessions", "choice", "now",
          "ask: listed to start again; auto: started again at once; off: let go", ("ask", "auto", "off"),
          group="sessions.restart"),
    Field("archive.hide_after_days", "Archive", "List archived sessions for (days)", "number", "now",
          "Older ones are kept, just not listed; 0: always listed", group="sessions.archive"),
    Field("search.full_text", "Search", "Search inside conversations (Cmd+K)", "choice", "now",
          "Prompts and replies are indexed on this machine, in its own file; auto: on, except on a node "
          "(a computer joined to a hub); off: the index is deleted", ("auto", "on", "off"), group="sessions.search"),
    Field("listen.language", "Summaries", "Language spoken and summarized in", "choice", "now",
          "auto: each reply's own; Read aloud and the glasses' summaries both follow it",
          ("auto", "zh", "en", "ja", "ko", "de", "fr", "es", "pt", "it"), group="voice.read_aloud"),
    Field("listen.prompt", "Summaries", "Read aloud: what the summarizer is told", "multiline", "now",
          "{language} is the language set (or the reply's own); the turn follows it, as data",
          group="voice.read_aloud", more=True),
    Field("listen.rounds", "Summaries", "Read aloud: earlier prompts given as context", "number", "now",
          "With what was said of each; 0: this turn only", group="voice.read_aloud", more=True),
    Field("listen.max_per_day", "Summaries", "Read aloud: summaries a day, at most", "number", "now",
          group="voice.read_aloud", more=True),
    Field("tts.provider", "Read aloud voice", "Voice made by", "choice", "now",
          "azure: Azure's neural voices, made on the hub (its key in the config file, tts.api_key_file); "
          "off: the phone's own voice", ("off", "azure"), group="voice.read_aloud"),
    Field("tts.region", "Read aloud voice", "Azure region", "text", "now", "The Speech resource's, e.g. eastus",
          group="voice.read_aloud", more=True),
    Field("tts.voice", "Read aloud voice", "Voice", "choice", "now",
          "Empty: by the language spoken (Chinese Xiaoxiao, English Ava Multilingual, …); a multilingual voice "
          "says mixed text in one voice", (
        "", "zh-CN-XiaoxiaoMultilingualNeural", "zh-CN-YunyiMultilingualNeural", "en-US-AvaMultilingualNeural",
        "en-US-AndrewMultilingualNeural", "en-US-EmmaMultilingualNeural", "en-US-BrianMultilingualNeural",
        "zh-CN-XiaoxiaoNeural", "zh-CN-XiaoyiNeural", "zh-CN-XiaochenNeural", "zh-CN-XiaohanNeural",
        "zh-CN-XiaomengNeural", "zh-CN-XiaomoNeural", "zh-CN-XiaoqiuNeural", "zh-CN-XiaoruiNeural",
        "zh-CN-XiaoshuangNeural", "zh-CN-XiaoxuanNeural", "zh-CN-XiaoyanNeural", "zh-CN-XiaozhenNeural",
        "zh-CN-YunxiNeural", "zh-CN-YunjianNeural", "zh-CN-YunyangNeural", "zh-CN-YunxiaNeural",
        "zh-CN-YunfengNeural", "zh-CN-YunhaoNeural", "zh-CN-YunyeNeural", "zh-CN-YunzeNeural",
        "en-US-AvaNeural", "en-US-AndrewNeural", "en-GB-SoniaNeural", "ja-JP-NanamiNeural", "ko-KR-SunHiNeural"),
          group="voice.read_aloud"),
    Field("tts.style", "Read aloud voice", "Speaking style", "choice", "now",
          "Empty: the voice's own; not every voice has every style",
          ("", "chat", "assistant", "customerservice", "cheerful", "calm", "gentle", "newscast"),
          group="voice.read_aloud", more=True),
    Field("tts.monthly_soft_cap", "Read aloud voice", "Characters a month, at most", "number", "now",
          "Then the phone's voice until the month turns (Azure's free tier: 500,000)",
          group="voice.read_aloud", more=True),
    Field("writes.window_minutes", "Teams", "Two sessions writing in one worktree: count writes of the last (minutes)",
          "number", "now", "File-editing tools only, not Bash", group="teams.together", more=True),
    Field("attachments.max_mb", "Attachments", "Largest file attached to a message (MB)", "number", "now",
          "Each file; kept 7 days on the machine its session runs on (a node: its own setting)",
          group="sessions.attachments"),
    Field("sessions.default_cwd", "New sessions", "Default folder", "text", "now",
          "Where one starts when given no folder (~ is the home folder); empty, or no such folder: home",
          group="sessions.new"),
    Field("fresh_start.message", "New sessions", "Fresh start: what a session is told after", "multiline", "now",
          "One sentence a line. {role}: its role (that line is left out when it has none); {previous}: where its "
          "earlier conversation is; a line naming my_team is left out where it cannot call muxtower's tools. "
          "Empty: the default, which points it at my_team and its team's playbook", group="sessions.new", more=True),
    Field("launch.mode", "New sessions", "Permission mode", "per_runtime", "now",
          "Per agent; unset: the agent's own settings decide", group="sessions.new"),
    # One `launch.args.<runtime>` per runtime of the daemon (`args`), listed here: `ARGS_FIELD`.
    Field("launch.agents_may_escalate", "New sessions", "Agents may start sessions above the default mode", "bool",
          "now", "Off: an agent's start_session never asks more than the default, nor bypass or full access",
          group="teams.together"),
    Field("concierge.enabled", "Concierge", "Concierge", "bool", "now",
          "One assistant you talk to instead of each session. It uses your plan only when it works: when you talk "
          "to it, watch a session, take a task, or check your Inbox weekly.", group="teams.concierge"),
    Field("concierge.runtime", "Concierge", "Runs on", "choice", "now",
          f"Automatic: the first agent here that can host it. Fixed while its model is set in the config file. "
          f"{RESTARTS}", group="teams.concierge",
          clears=("concierge.model",)),
    Field("concierge.name", "Concierge", "Name", "text", "now", RESTARTS, group="teams.concierge", more=True),
    Field("concierge.model", "Concierge", "Model", "text", "now",
          f"E.g. sonnet or opus; empty: its agent's usual one. {RESTARTS}", group="teams.concierge"),
    Field("concierge.remote_control", "Concierge", "Also reachable from the agent's own apps", "bool", "now",
          RESTARTS, group="teams.concierge", more=True),
    Field("summaries.provider", "Summaries", "Summarize replies with", "choice", "now",
          "A long reply is shortened by this agent's CLI",
          group="voice.read_aloud", switch_off="off",
          switch_none="No agent here can summarize"),  # its choices: the runtimes that summarize
    Field("summaries.model", "Summaries", "Model", "text", "now", "Empty: the CLI's default",
          group="voice.read_aloud", more=True),
    Field("summaries.min_chars", "Summaries", "Summarize replies longer than (characters)", "number", "restart",
          group="voice.read_aloud", more=True),
    Field("summaries.eager", "Summaries", "Also when a session starts needing you", "bool", "restart",
          group="voice.read_aloud", more=True),
    Field("asr.provider", "Voice input", "Speech recognition", "choice", "restart",
          "Its API key is set in the config file", ("off", "groq", "openai"), group="voice.dictation"),
    Field("asr.model", "Voice input", "Model", "text", "restart", "Empty: the provider's default",
          group="voice.dictation", more=True),
    Field("asr.language", "Voice input", "Language", "text", "restart", "E.g. zh; empty: detected per recording",
          group="voice.dictation", more=True),
    Field("remote_control.enabled", "Remote Control", "List Remote Control sessions", "bool", "restart",
          group="sessions.remote_control"),
    Field("remote_control.poll_seconds", "Remote Control", "Look every (seconds)", "number", "restart",
          group="sessions.remote_control", more=True),
    Field("codex.headless", "Codex", "Headless Codex sessions", "bool", "restart", group="sessions.codex"),
    Field("codex.sandbox", "Codex", "Sandbox", "choice", "restart", "",
          ("read-only", "workspace-write", "danger-full-access"), ("Read only", "Workspace", "Full access"),
          group="sessions.codex", more=True),
    Field("codex.approval_policy", "Codex", "Ask before", "choice", "restart", "",
          ("untrusted", "on-request", "never"), ("Untrusted", "On request", "Never"),
          group="sessions.codex", more=True),
    Field("codex.model", "Codex", "Model", "text", "restart", "Empty: Codex's default",
          group="sessions.codex", more=True),
    Field("usage.cpu_percent", "Usage alerts", "CPU above (% of one core, 1 min)", "number", "now",
          group="advanced.alerts"),
    Field("usage.tick_ms", "Usage alerts", "Screen capture slower than (ms)", "number", "now", group="advanced.alerts"),
    Field("usage.rss_mb", "Usage alerts", "Memory above (MB)", "number", "now", group="advanced.alerts"),
    Field("plan_usage.enabled", "Plan usage", "Read Claude, Codex, and Antigravity plan usage", "bool", "now",
          "Every machine reads the plans its own CLIs are signed into, every 5 minutes, without ever signing them in "
          "again; off: no machine reads them", group="notifications.plan_usage"),
    Field("updates.check", "Updates", "Tell me when a newer muxtower is out", "bool", "now",
          "The hub asks PyPI once a day, sending nothing about you; a line in Daemons once yours is a week old, "
          "or at once for a security or data-loss fix; never a notification", group="notifications.updates"),
    Field("triggers.start_mode", "Triggers", "Sessions a trigger starts: permission mode", "per_runtime", "now",
          "Per agent; never above its New sessions default unless agents may start sessions above it",
          group="teams.triggers"),
    Field("inbox.cleanup", "Inbox", "Weekly: the concierge asks you about stale items", "bool", "now",
          "One task to the concierge a week, only when there are any", group="teams.inbox"),
    Field("inbox.stale_days", "Inbox", "An item is stale after (days untouched)", "number", "now",
          group="teams.inbox", more=True),
    Field("inbox.due_hour", "Inbox", "A due date without a time falls due at (hour, 0 to 23)", "number", "now",
          group="teams.inbox", more=True),
    Field("inbox.timezone", "Inbox", "Your time zone", "text", "now",
          "An IANA name, e.g. Europe/Berlin; empty: the hub's own", group="teams.inbox"),
)  # fmt: skip

BY_KEY = {f.key: f for f in FIELDS}
ARGS_PREFIX = "launch.args."  # then a runtime's name: its extra arguments (`LaunchSettings.args`)


def args_field(runtime: str, label: str) -> Field:
    """`launch.args.<runtime>`: one per runtime, listed right after `launch.mode`."""
    return Field(
        f"{ARGS_PREFIX}{runtime}",
        "New sessions",
        f"{label} extra arguments",
        "args",
        "now",
        group="sessions.new",
        more=True,
    )


def field_of(key: str) -> Field | None:
    """The catalog's field for `key`, a runtime's extra arguments too (whatever runtimes this daemon has)."""
    if key.startswith(ARGS_PREFIX):
        return args_field(key.removeprefix(ARGS_PREFIX), key.removeprefix(ARGS_PREFIX))
    return BY_KEY.get(key)


DEVICE_PREFIX = "device."  # the app's own settings (kept in the browser): never a key of this catalog


def check_fields(fields: tuple[Field, ...]) -> None:
    """Each field is in a known group; none takes the app's keys; a group holding rows that act only on the hub
    and rows set per machine says so (`Group.mixed`), and one that says so holds both."""
    groups = {g.id: g for g in GROUPS}
    kinds: dict[str, set[bool]] = {}
    for f in (*fields, args_field("runtime", "Runtime")):
        if f.group not in groups:
            raise ValueError(f"{f.key}: no group {f.group!r} in layout.py")
        if f.key.startswith(DEVICE_PREFIX):
            raise ValueError(f"{f.key}: {DEVICE_PREFIX}* keys are the app's own")
        if f.switch_off is not None and (f.kind != "choice" or (f.choices and f.switch_off not in f.choices)):
            raise ValueError(f"{f.key}: switch_off names one of its choices")
        if any(c not in {g.key for g in fields} for c in f.clears):
            raise ValueError(f"{f.key}: clears a setting the catalog does not have")
        kinds.setdefault(f.group, set()).add(f.hub_only)
    for group, seen in kinds.items():
        if groups[group].mixed != (len(seen) > 1):
            raise ValueError(f"{group}: mixed is {groups[group].mixed}, its rows say {len(seen) > 1}")


check_fields(FIELDS)
