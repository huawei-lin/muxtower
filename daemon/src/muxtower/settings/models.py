"""A setting as the app sees it: its value, where it comes from, when a change applies, where it is shown."""

from typing import Any, Literal

from pydantic import BaseModel, Field

from muxtower.runtimes.models import ModeInfo

Source = Literal["default", "app", "config_file"]


class SettingView(BaseModel):
    key: str = Field(description="dotted, as in the config file: `recovery.mode` is `[recovery] mode`")
    section: str
    label: str
    help: str
    kind: Literal["choice", "bool", "number", "text", "args", "multiline", "per_runtime"]
    choices: list[str]
    choice_labels: list[str] = Field(
        default_factory=list, description="what to show for each of `choices`, in order; empty: the choices themselves"
    )
    runtime_choices: dict[str, list[str]] = Field(
        default_factory=dict, description="per_runtime: each runtime's choices (its permission modes); value maps some"
    )
    runtime_modes: dict[str, list[ModeInfo]] = Field(
        default_factory=dict, description="Permission menu labels and ordering by runtime, as in RuntimeInfo."
    )
    runtime_labels: dict[str, str] = Field(
        default_factory=dict, description="per_runtime: each runtime's label (RuntimeInfo.label), to show for its name"
    )
    value: Any = Field(description="what applies: once the daemon restarts, where `pending`")
    default: Any
    source: Source = Field(description="config_file: set there, and not changed from the app")
    applies: Literal["now", "restart"]
    pending: bool = Field(description="changed since the daemon started: applies when it restarts")
    hub_only: bool = Field(default=False, description="acts only on the hub: a node's settings leave it out")
    # Where the app shows it (`layout.py`). Defaults, so a view from an older node still reads; the hub fills in
    # what such a node leaves out (`routes.py`).
    group: str = Field(default="", description="the id of its group in `layout`; empty: an older node's, unplaced")
    more: bool = Field(default=False, description="shown under its group's More")
    switch_off: str | None = Field(
        default=None, description="the choice that means off: shown as a switch, the choice itself only while on"
    )
    switch_on: str | None = Field(
        default=None,
        description="with switch_off: the choice turning it on picks (what this machine can use); none: none can",
    )
    switch_none: str = Field(
        default="", description="with switch_off: what the switch says while nothing here can turn it on (no switch_on)"
    )
    hidden: bool = Field(default=False, description="nothing to choose here now: not shown")
    offer: bool = Field(
        default=False,
        description="offered once, apart from the page: '{label}: {help}' with Turn on (true) and Not now (false)",
    )
