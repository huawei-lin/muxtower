"""What to keep when a pane disappears or tmux retains it after exit."""

import logging
from pathlib import Path

from muxtower.agents.home import within
from muxtower.sessions.interrupted import abnormal_exit, gone
from muxtower.sessions.ports import SessionRecord, SessionSource
from muxtower.sessions.service import SessionService
from muxtower.terminal.ports import PaneInfo

logger = logging.getLogger("muxtower.monitor")


def launched(record: SessionRecord, pane: PaneInfo) -> bool:
    return (
        record.source == SessionSource.LAUNCHED
        and record.id == pane.session_id
        and record.tmux_session == pane.session_name
        and record.server_id == pane.server_id
    )


def _interrupt(svc: SessionService, record: SessionRecord) -> None:
    # A first hook can be followed by a crash before the monitor ever sees the live pane.
    live = svc.live.get(record.id)
    path = live.hook_transcript if live else None
    root = record.account.root if record.account else record.launch_home
    if not record.agent_id and path and root and within(Path(root), path) and Path(path).is_file():
        svc.know_agent(record, path)
    svc.interrupt(record)


def settle_exit(
    svc: SessionService, seen: SessionRecord, listed: PaneInfo | None, previous_server: str | None, generation: int
) -> bool:
    """Under the same lock as archive. Recheck the exact pane and record after the listing: a respawn,
    archive or new launch can change either. A missed pane can itself be a retained dead one."""
    pane = svc.tmux.pane_info(seen.pane)
    if listed and (not pane or (pane.server_id, pane.pid, pane.dead) != (listed.server_id, listed.pid, listed.dead)):
        return False
    server = pane.server_id if pane else svc.tmux.server_id(seen.pane.socket)
    record = svc.repo.get(seen.id)
    if svc.launch_generation() != generation:  # a launch began during the direct checks
        return False
    if not record or record.pane != seen.pane or record.hook_token_hash != seen.hook_token_hash:
        return False
    if pane and not pane.dead and server == record.server_id:
        return False
    owned = pane is not None and pane.dead and launched(record, pane)
    if record.interrupted_at:
        if pane and owned:  # a previous cleanup failed after the record was saved
            svc.tmux.discard_dead(pane)
        return False

    keep = record.source == SessionSource.LAUNCHED or record.agent_id is not None
    if not svc.ended_early(record):
        interrupted = gone(record, server, previous_server) == "interrupted"
        if pane and pane.dead:
            runtime = svc.runtime_of(record)
            interrupted |= abnormal_exit(pane, resumable=bool(runtime and runtime.config.resume))
            interrupted |= record.source == SessionSource.LAUNCHED and not owned
        if keep and interrupted:
            logger.info("session %s was interrupted", record.id)
            _interrupt(svc, record)
        else:
            logger.info("session %s is gone", record.id)
            last = svc.view(record)
            svc.forget(record.id)
            svc.vanished(last)
    if pane and owned:  # durable decision first, then tmux verifies ownership and death again
        svc.tmux.discard_dead(pane)
    return True
