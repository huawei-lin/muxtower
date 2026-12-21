"""A terminal can show more than one conversation. Its hook token names the launch, not the thread."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import TYPE_CHECKING

from muxtower.agents.home import within
from muxtower.runtimes.models import AgentState
from muxtower.sessions.live import HookState, LiveSession
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS, agent_id_of

if TYPE_CHECKING:
    from muxtower.hooks.events import HookEvent
    from muxtower.sessions.ports import SessionRecord

TERMINAL_NOTE = "This terminal has hosted a side chat. Check the active thread and answer in Terminal."
ROOTS_NOTE = "This terminal has more than one conversation open. Check the active thread and answer in Terminal."


def note_of(live: LiveSession) -> str:
    return ROOTS_NOTE if live.conflict and not live.multiple_threads else TERMINAL_NOTE


def generation(record: SessionRecord, pid: int = 0) -> str:
    # Same launch across daemon restarts. Relaunch rotates the hook credential, even for the same id.
    fields = [record.hook_token_hash, record.server_id, record.pane.socket, record.pane.pane_id]
    if not record.hook_token_hash:
        fields.append(str(pid))
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def restore(live: LiveSession, record: SessionRecord, key: str | None, raw: str | None) -> None:
    kind = TRANSCRIPT_FORMATS.get(key or "")
    state = HookState.load(raw) if raw else None
    if kind and kind.identify:
        if not record.hook_token_hash:
            # A tokenless snapshot proves no content. Check only its guard against
            # the next live pane observation, without any tmux I/O on this path.
            if state and state.multiple_threads:
                live.adopted_guard = state.launch
            return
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
        live.pending_start = state.pending_start
        live.conflict = state.conflict
    if state:
        live.hook = state
        live.last_message = state.last_message


def stamp(live: LiveSession, record: SessionRecord) -> None:
    if not live.main_thread and not live.multiple_threads and not live.pending_start and not live.conflict:
        return
    if live.hook is None:
        live.hook = HookState(AgentState.UNKNOWN, time.monotonic())
    live.hook.launch = generation(record)
    live.hook.main_thread = live.main_thread
    live.hook.multiple_threads = live.multiple_threads
    live.hook.pending_start = live.pending_start
    live.hook.conflict = live.conflict


def accept(
    live: LiveSession, record: SessionRecord, key: str | None, event: HookEvent, only_open: int | None = None
) -> bool | None:
    """Under the session writer lock, after authenticating. Never bind by event arrival time. None: refused unless
    it is a root this session never showed and the pane's agent holds only its rollout open, both read outside
    the lock (`only_open`: `live.revision` when they were found to hold; a change since voids them)."""
    kind = TRANSCRIPT_FORMATS.get(key or "")
    if not kind or not kind.identify:
        return True
    path, reported = event.transcript_path, event.session_id
    if not path and live.main_thread and reported == live.main_thread:
        return True
    home = record.launch_home
    origin = kind.identify(home, path) if path and home else None
    if origin and origin[2]:
        live.multiple_threads = True
    if not origin or origin[0] != reported:
        # A stale or contradictory path can hide an attachment. The index can only
        # establish the guard, never authorize a report or a main-thread switch.
        if not live.multiple_threads and home and reported and kind.indexed:
            other = kind.indexed(home, reported)
            if other and other != path:
                indexed = kind.identify(home, other)
                if indexed and indexed[0] == reported and indexed[2]:
                    live.multiple_threads = True
        if not origin and path and reported and event.hook_event_name == "SessionStart" and home:
            # /new can run before the first record is flushed. Keep no event content, and
            # only a path inside the launch home that names the reported thread.
            if Path(path).is_absolute() and within(Path(home), path) and kind.agent_id(path) == reported:
                live.pending_start = (reported, path)
        return False
    thread, helper, _ = origin
    if helper:
        return False
    started = event.hook_event_name == "SessionStart" or live.pending_start == (thread, path)
    if started:
        live.pending_start = None
    # The stored id can veto a late event before the first capture, never authorize one.
    current = live.main_thread or agent_id_of(live.transcript, key) or record.agent_id
    if current and current != thread:
        # Only a verified main SessionStart can replace a still active main. Late Stop,
        # SessionEnd and tool reports from the previous root must not switch it back.
        # Its SessionStart may have been missed (the daemon down, a hook timed out): a root this session never
        # showed yields to it when the pane holds only its rollout open (checked by the caller, `only_open`).
        if not started:
            if current != live.main_thread:
                return False
            if only_open is None:
                return None
            if only_open != live.revision:
                return False
        live.hook = None
        live.last_message = None
        live.pending_start = None  # another root's /new, older than this switch, can no longer prove a start
    live.main_thread = thread
    return True
