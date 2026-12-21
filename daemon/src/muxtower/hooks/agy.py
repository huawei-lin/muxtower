"""Antigravity command hooks. Installing either bridge is a separate, explicit operation."""

from collections.abc import Mapping
from types import MappingProxyType

from muxtower.hooks import agy_bridge, agy_install
from muxtower.hooks.events import NOTHING_ASKS, HookEvent
from muxtower.hooks.file_events import LocalReport
from muxtower.hooks.ports import HOOK_TOKEN_ENV, MCP_TOKEN_ENV, HookLaunch, session_token


class AgyHooks:
    name = agy_bridge.HARNESS
    asking = NOTHING_ASKS  # Only the visible dialog tells us what the owner can answer.
    guards: frozenset[str] = frozenset()
    guarded_settings: Mapping[str, object] = MappingProxyType({})

    def launch_args(self, launch: HookLaunch) -> list[str]:
        return []

    def launch_env(self, launch: HookLaunch) -> dict[str, str]:
        state = launch.files.parent
        env = {}
        if agy_bridge.port(launch.url, agy_bridge.HOOK_PATH) and agy_install.enabled(state, "hook"):
            env[agy_bridge.HOOK_URL_ENV] = launch.url
            env[agy_bridge.HOOK_SESSION_ENV] = launch.session_id
            env[HOOK_TOKEN_ENV] = launch.token
        if (
            launch.mcp_url
            and agy_bridge.port(launch.mcp_url, agy_bridge.MCP_PATH)
            and agy_install.enabled(state, "mcp")
        ):
            env[agy_bridge.MCP_URL_ENV] = launch.mcp_url
            env[agy_bridge.MCP_SESSION_ENV] = launch.session_id
            env[MCP_TOKEN_ENV] = session_token(launch.session_id, launch.token)
        return env

    def event(self, body: bytes) -> HookEvent:
        try:
            event = agy_bridge.report(body)
        except (ValueError, RecursionError):
            raise ValueError("invalid hook event") from None
        name = str(event["hookEventName"])
        message = None
        if name == "Stop":
            if event.get("terminationReason") == "ERROR":
                name, message = "StopFailure", "Antigravity execution error"
            elif event.get("terminationReason") == "USER_CANCELED":
                name = "Interrupt"
            elif event.get("fullyIdle") is False:
                name = "BackgroundWait"  # Still busy until a final Stop or the usual stale-hook timeout.
        return LocalReport(
            hook_event_name=name,
            message=message,
            harness=self.name,
            hint=(str(event["conversationId"]), str(event["transcriptPath"])) if "conversationId" in event else None,
        )
