"""A terminal can show more than one conversation. Its hook token names the launch, not the thread."""

from __future__ import annotations

import hashlib
import json
import time
from typing import TYPE_CHECKING

from muxtower.runtimes.models import AgentState
from muxtower.sessions.live import HookState, LiveSession
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS, agent_id_of

if TYPE_CHECKING:
    from muxtower.hooks.events import HookEvent
    from muxtower.sessions.ports import SessionRecord

TERMINAL_NOTE = "This terminal has hosted a side chat. Check the active thread and answer in Terminal."


def generation(record: SessionRecord) -> str:
    # Same launch across daemon restarts. Relaunch rotates the hook credential, even for the same id.
    fields = [record.hook_token_hash, record.server_id, record.pane.socket, record.pane.pane_id]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def restore(live: LiveSession, record: SessionRecord, key: str | None, raw: str | None) -> None:
    kind = TRANSCRIPT_FORMATS.get(key or "")
    state = HookState.load(raw) if raw else None
    if kind and kind.identify and record.hook_token_hash:
        # Old hook snapshots have no proof of which thread sent the last event.
        if state is None or state.launch != generation(record):
            if (state is None or not state.launch) and record.agent_id and record.launch_home and kind.indexed:
                path = kind.indexed(record.launch_home, record.agent_id)
                origin = kind.identify(record.launch_home, path) if path else None
                if origin and origin[0] == record.agent_id and origin[2]:
                    live.multiple_threads = True
                    live.attached_id = record.agent_id
            return
        live.multiple_threads = state.multiple_threads
        live.main_thread = state.main_thread
    if state:
        live.hook = state
        live.last_message = state.last_message


def stamp(live: LiveSession, record: SessionRecord) -> None:
    if not live.main_thread and not live.multiple_threads:
        return
    if live.hook is None:
        live.hook = HookState(AgentState.UNKNOWN, time.monotonic())
    live.hook.launch = generation(record)
    live.hook.main_thread = live.main_thread
    live.hook.multiple_threads = live.multiple_threads


def accept(live: LiveSession, record: SessionRecord, key: str | None, event: HookEvent) -> bool:
    """Under the session writer lock, after authenticating. Never bind by event arrival time."""
    kind = TRANSCRIPT_FORMATS.get(key or "")
    if not kind or not kind.identify:
        return True
    path = event.transcript_path
    if not path:
        if live.main_thread and event.session_id == live.main_thread:
            return True
        # Missing path: the index may prove attachment, never a main-thread transition.
        if event.session_id and record.launch_home and kind.indexed:
            path = kind.indexed(record.launch_home, event.session_id)
    origin = kind.identify(record.launch_home, path) if path and record.launch_home else None
    if origin is None:
        return False
    thread, helper, attached = origin
    if attached:
        live.multiple_threads = True
    if not event.transcript_path or helper or (event.session_id is not None and event.session_id != thread):
        return False
    current = live.main_thread or agent_id_of(live.transcript, key)
    if current and current != thread:
        # Only a verified main SessionStart can replace a still active main. Late Stop,
        # SessionEnd and tool reports from the previous root must not switch it back.
        if event.hook_event_name != "SessionStart":
            return False
        live.hook = None
        live.last_message = None
    live.main_thread = thread
    return True
