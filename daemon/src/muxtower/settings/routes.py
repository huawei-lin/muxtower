from typing import Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from muxtower.auth.deps import CurrentDevice
from muxtower.errors import Conflict, Invalid
from muxtower.settings.catalog import HUB_ONLY, field_of
from muxtower.settings.layout import GROUP_IDS, OTHER_GROUP, SettingsLayout, layout
from muxtower.settings.models import SettingView
from muxtower.settings.old_keys import MODE_KEY
from muxtower.settings.service import SettingsService

router = APIRouter(prefix="/v1", tags=["settings"])

NodeName = Query(default=None, description="a node of this hub: its settings, over the link, instead of this daemon's")


class MachineSettings(BaseModel):
    machine: str
    settings: list[SettingView]
    layout: SettingsLayout = Field(default_factory=layout, description="where the app shows them: categories, groups")


class ChangeSettings(BaseModel):
    values: dict[str, Any] = Field(description="dotted key → value; null puts it back to its default", min_length=1)


def _on_node(request: Request, node: str, method: str, params: dict[str, Any]) -> list[SettingView]:
    try:
        result = request.app.state.node_sessions.call(node, method, params)
    except Invalid as exc:
        if "unknown method" in str(exc):
            raise Conflict(f"{node} runs a muxtower without settings in the app; update it first") from exc
        raise
    return [SettingView.model_validate(s) for s in result]


def _on_this_node(settings: list[SettingView]) -> list[SettingView]:
    """A node's settings as the app shows them: not those that act only on the hub (by the hub's catalog,
    an older node not saying so), each placed. Where a node gives no group (an older one) or one this hub does
    not have (a newer one), the hub's catalog places it, and a key the hub does not know goes under Other; a
    group the hub has is kept as the node gave it. What the node works out from what it has (`switch_on`,
    `hidden`) is never filled in here: that is the node's to say."""
    placed = []
    for s in settings:
        if s.key.startswith(HUB_ONLY):
            continue
        if s.group not in GROUP_IDS:  # none (an older node), or one this hub's app cannot show (a newer node's)
            known = field_of(s.key)
            s = s.model_copy(update={"group": known.group, "more": known.more} if known else {"group": OTHER_GROUP})
        placed.append(s)
    return placed


@router.get("/settings")
def get_settings(request: Request, _: CurrentDevice, node: str | None = NodeName) -> MachineSettings:
    """The features the app may change, with where each value comes from and when a change applies."""
    if node:
        return MachineSettings(machine=node, settings=_on_this_node(_on_node(request, node, "settings", {})))
    service: SettingsService = request.app.state.feature_settings
    return MachineSettings(machine=request.app.state.daemon_name, settings=service.views())


@router.patch("/settings")
def change_settings(
    body: ChangeSettings, request: Request, device: CurrentDevice, node: str | None = NodeName
) -> MachineSettings:
    """Changes some (all or none); a key the config file sets is refused. Each change is audited."""
    if node:
        if hub_only := [k for k in body.values if k.startswith(HUB_ONLY)]:
            raise Invalid(f"{', '.join(hub_only)}: set on the hub (it acts only there)")
        listed = _on_this_node(_on_node(request, node, "set_settings", {"values": body.values, "actor": device.name}))
        request.app.state.audit.record(device.name, "settings", None, f"on {node}: {', '.join(body.values)}")
        if "sessions.default_cwd" in body.values:  # what the hub says of it (my_team, the app) follows
            try:
                folder = request.app.state.node_sessions.call(node, "default_folder", {})
                request.app.state.nodes.set_default_folder(node, folder)
            except Exception:  # noqa: BLE001, S110 - an older node: told on its next link
                pass
        mode_view = next((s for s in listed if s.key == MODE_KEY), None)
        if mode_view is not None and isinstance(mode_view.value, dict):
            request.app.state.nodes.set_default_modes(
                node, {str(k): str(v) for k, v in mode_view.value.items() if isinstance(v, str)}
            )
        return MachineSettings(machine=node, settings=listed)
    service: SettingsService = request.app.state.feature_settings
    return MachineSettings(machine=request.app.state.daemon_name, settings=service.change(body.values, device.name))
