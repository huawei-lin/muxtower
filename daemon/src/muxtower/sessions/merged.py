"""One entry for an agent reached two ways: a tmux pane here whose Claude Code also runs Remote Control."""

from muxtower.sessions.models import PendingAction, Session, StateSource


def deeper(start: str, working: str) -> str | None:
    """Where an agent works now, when that lies inside the folder it started in (an agent started in
    ~/projects that works in ~/projects/web): shown, but it stays listed where it started."""
    if start and working.startswith(start.rstrip("/") + "/"):
        return working
    return None


def with_detail(local: Session, remote: Session) -> PendingAction | None:
    """What the pane waits on, with the tool and command the remote side heard asked for, when the pane
    knows only what its dialog shows (no hooks): what was asked, as sent, over what was read off the screen."""
    pending, asked = local.pending, remote.pending
    if pending is None or asked is None or not asked.options or pending.state != asked.state:
        return pending
    if local.state_source != StateSource.SCREEN and pending.detail:
        return pending
    return pending.model_copy(
        update={"tool_name": asked.tool_name or pending.tool_name, "detail": asked.detail or pending.detail}
    )


def merged(local: Session, remote: Session, named: bool = False) -> Session:
    """The tmux entry, with the remote side's name (unless the owner named it in muxtower: `named`),
    conversation, summary, origin and where it came from (a fork, a side chat)."""
    return local.model_copy(
        update={
            "pending": with_detail(local, remote),
            "goal": remote.goal or local.goal,
            "name": local.name if named else remote.name,
            "agent_name": remote.name,
            "origin": remote.origin,
            "summary": remote.summary,
            "unread": remote.unread,
            # The remote log knows when the agent last did something; the local clock restarts with
            # the daemon.
            "updated_at": remote.updated_at,
            "output_at": remote.output_at,
            "cwd": local.cwd or remote.cwd,
            # Its transcript's latest folder (it follows a `cd`), else the remote side's.
            "working_dir": local.working_dir or deeper(local.cwd, remote.cwd),
            "last_message": local.last_message or remote.last_message,
            "capabilities": local.capabilities.model_copy(update={"conversation": True}),
            "fork_of": local.fork_of or remote.fork_of,
            "side_chat": local.side_chat or remote.side_chat,
        }
    )
