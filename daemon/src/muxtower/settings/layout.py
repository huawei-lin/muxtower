"""Where the app shows each setting: its categories, and the groups inside them in page order. Each catalog field
names its group (`catalog.Field.group`); a group may also hold blocks the app draws itself (`panels`: the
dictionary, the playbook, …), placed here by id. The app holds no list of its own: a new setting lands where its
group is, with no app change.

The app's own settings (kept in the browser: push, Live's microphone, …) name these groups too, under keys of
their own (`device.*`), which no catalog key ever uses (`catalog.py` checks it)."""

from dataclasses import dataclass

from pydantic import BaseModel, Field


@dataclass(frozen=True)
class Category:
    id: str
    title: str
    help: str = ""


@dataclass(frozen=True)
class Group:
    id: str  # "<category>.<name>"
    title: str  # shown small, uppercase, above the group
    help: str = ""
    panels: tuple[str, ...] = ()  # blocks the app draws itself, by id, after the group's rows; one it lacks: none
    # Its rows both act only on the hub and are per machine (a picker changes the latter only). Unset: one kind.
    mixed: bool = False

    @property
    def category(self) -> str:
        return self.id.split(".", 1)[0]


OTHER_GROUP = "advanced.other"  # where a key the hub does not know goes (a newer node's)

CATEGORIES: tuple[Category, ...] = (
    Category("notifications", "Notifications", "What reaches you, and where"),
    Category("sessions", "Sessions", "How sessions start, end and are found"),
    Category("voice", "Voice", "Read aloud, dictation and Live"),
    Category("teams", "Teams", "How your agents work together"),
    Category("machines", "Machines", "The hub, the computers joined to it, and paired devices"),
    Category("security", "Security", "Failed sign-ins, pairing and devices revoked"),
    Category("device", "This device", "What only this phone or browser keeps"),
    Category("advanced", "Advanced", "Diagnostics, usage and limits"),
)

GROUPS: tuple[Group, ...] = (
    Group("notifications.device", "This device"),
    Group("notifications.plan_usage", "Plan usage", panels=("plan-accounts",)),
    Group("notifications.agent_started", "Sessions an agent starts"),
    Group("notifications.updates", "Updates"),
    Group("sessions.new", "New sessions", mixed=True),
    Group("sessions.restart", "After a restart"),
    Group("sessions.archive", "Archive"),
    Group("sessions.search", "Search", panels=("search-status",)),
    Group("sessions.remote_control", "Remote Control"),
    Group("sessions.codex", "Codex"),
    Group("sessions.attachments", "Attachments"),
    Group("sessions.list", "Session list", panels=("vendor-marks",)),
    Group("voice.read_aloud", "Read aloud", panels=("tts-status",), mixed=True),
    Group("voice.dictation", "Dictation", panels=("dictionary",)),
    Group("voice.live", "Live mode", panels=("voice-commands", "car")),
    Group("teams.playbook", "Playbook", panels=("playbook",)),
    Group("teams.triggers", "Triggers", panels=("triggers",)),
    Group("teams.concierge", "Concierge"),
    Group("teams.inbox", "Todo"),
    Group("teams.together", "Working together"),
    Group("machines.list", "Machines", panels=("machines", "join")),
    Group("machines.devices", "Phones and browsers", panels=("devices",)),
    Group("security.history", "Security history", panels=("history",)),
    Group("device.app", "App", panels=("install",)),
    Group("device.daemons", "Daemons on this device", panels=("daemons-here",)),
    Group("device.connections", "How this device reaches each daemon", panels=("connections",)),
    Group("device.live", "Live"),
    Group("advanced.diagnostics", "Diagnostics", panels=("diagnostics", "push-log")),
    Group("advanced.usage", "Machine usage", panels=("usage",)),
    Group("advanced.alerts", "Usage alerts"),
    Group("advanced.locked", "Set by the config file", panels=("locked",)),
    Group(OTHER_GROUP, "Other", "settings this hub does not know, from a newer computer joined to it"),
)

GROUP_IDS = {g.id for g in GROUPS}


class CategoryView(BaseModel):
    id: str
    title: str
    help: str


class GroupView(BaseModel):
    id: str
    category: str = Field(description="the id of its category")
    title: str
    help: str
    panels: list[str] = Field(description="blocks the app draws itself, by id, after the group's rows")
    mixed: bool = Field(description="holds rows that act only on the hub and rows set per machine")


class SettingsLayout(BaseModel):
    """The page: categories in order, and the groups in page order (each names its category)."""

    categories: list[CategoryView]
    groups: list[GroupView]


def layout() -> SettingsLayout:
    return SettingsLayout(
        categories=[CategoryView(id=c.id, title=c.title, help=c.help) for c in CATEGORIES],
        groups=[
            GroupView(id=g.id, category=g.category, title=g.title, help=g.help, panels=list(g.panels), mixed=g.mixed)
            for g in GROUPS
        ],
    )
