"""How a session muxtower runs is shown: what its record, live state and runtime make of it."""

from typing import TYPE_CHECKING

from muxtower.runtimes.models import ATTENTION_STATES, AgentState, Queue
from muxtower.sessions.interrupted import interrupted_view
from muxtower.sessions.launch import effort_of, extra_args_of, mode_of, model_of
from muxtower.sessions.merged import deeper
from muxtower.sessions.models import Capabilities, Session
from muxtower.sessions.naming import as_seen, chosen
from muxtower.sessions.pane_threads import note_of
from muxtower.sessions.ports import SessionRecord, SessionSource
from muxtower.sessions.transcript_formats import agent_id_of
from muxtower.side_chat.adapters import ADAPTERS
from muxtower.side_chat.identity import side_key

if TYPE_CHECKING:
    from muxtower.runtimes.spec import Runtime
    from muxtower.sessions.service import SessionService


def session_view(svc: "SessionService", record: SessionRecord) -> Session:
    """A session muxtower started or adopted, as listed: its state merged from hooks and screen."""
    runtime = svc.runtime_of(record)
    account = record.account.label if record.account else None
    if record.account and runtime and svc.accounts:
        account = svc.accounts.display(runtime.config, record.account)
    if record.interrupted_at:
        seg_active = svc.segments.active(record.id) if svc.segments else None
        h_status = (
            seg_active.handoff_status
            if seg_active and seg_active.handoff_status in ("pending_wake", "syncing", "failed")
            else None
        )
        history = svc.segments.runtime_history(record.id, exclude_runtime=record.runtime) if svc.segments else []
        title = None
        if not (record.named or record.named_at is not None) and svc.names is not None:
            title = svc.names.latest_agent(record.id)
        name = chosen(record, title, None)[0]
        return interrupted_view(
            record,
            runtime=runtime,
            concierge=svc.is_concierge(record.id),
            can_switch_runtime=len(svc.runtimes) > 1,
            has_segments=seg_active is not None,
        ).model_copy(update={"account": account, "name": name, "handoff_status": h_status, "runtime_history": history})
    live = svc.live_of(record.id)
    seg_active = svc.segments.active(record.id) if svc.segments else None
    handoff_status = (
        seg_active.handoff_status
        if seg_active and seg_active.handoff_status in ("pending_wake", "syncing", "failed")
        else None
    )
    runtime_history = svc.segments.runtime_history(record.id, exclude_runtime=record.runtime) if svc.segments else []
    eff = svc.effective(record)
    if eff.pending is not None and runtime is not None and eff.pending.options:
        eff.pending.recommended = runtime.choose_option(eff.state, eff.pending.options)
    pending = eff.pending
    if pending is not None and live.shared:
        pending = pending.model_copy(update={"note": note_of(live)})
    elif pending is not None and live.trust_note and eff.state == AgentState.NEEDS_TRUST:
        pending = pending.model_copy(update={"note": live.trust_note})
    activity = record.activity_at or record.last_active_at or record.created_at
    return Session(
        id=record.id,
        name=chosen(record, live.title, as_seen(record, live.title, live.title_origin))[0],
        agent_name=live.title,
        permission_mode=mode_of(record.launch_args, runtime.config) if runtime else None,
        model=model_of(record.launch_args, runtime.config) if runtime else None,
        effort=effort_of(record.launch_args, runtime.config) if runtime else None,
        extra_args=extra_args_of(record.launch_args, runtime.config) if runtime else [],
        runtime=record.runtime,
        account_id=record.account.id if record.account else None,
        account=account,
        cwd=record.cwd,
        working_dir=deeper(record.cwd, live.works_in) if live.works_in else None,
        source=record.source,
        tmux_socket=record.pane.socket,
        tmux_session=record.tmux_session,
        tmux_pane=record.pane.pane_id,
        remote_id=live.remote_id or live.linked_id,
        alt_screen=live.alt_screen,
        terminal_attached=live.attached,
        in_background=live.in_background,
        suggestion=live.suggestion,
        queue=live.queue if eff.state == AgentState.BUSY else Queue.NONE,
        goal=live.goal,
        background_tasks=[*live.background_tasks, live.timer] if live.timer else list(live.background_tasks),
        capabilities=Capabilities(
            screen=True,
            # its transcript, its prior switched segments, or its server's (offered from its launch on)
            conversation=not live.conflict
            and (
                live.transcript is not None
                or live.linked_id is not None
                or seg_active is not None
                or _offered(svc, record, runtime)
            ),
            keys=[],
            resize=True,
            rename=True,
            terminate=record.source == SessionSource.LAUNCHED,
            archive=True,
            images=True,  # saved here and pasted in as their paths
            holds_dialog_input=bool(runtime and runtime.has_dialogs and runtime.holds_input(eff.matched_rule)),
            bang_commands=bool(runtime and runtime.config.bang_commands),
            shell_prefixes=list(runtime.config.shell_prefixes) if runtime else [],
            submit_checked=bool(runtime and runtime.config.submit is not None),
            left_backgrounds=bool(runtime and runtime.config.left_backgrounds),
            digits_pick=bool(runtime and runtime.config.approve.digits_pick),
            linked_thread=bool(runtime and runtime.config.linked_thread),
            # bound to Remote Control (the monitor's id); a linked server's session is not
            remote_control=live.remote_id is not None and not (runtime and runtime.config.linked_thread),
            # its TOML steps, or a linked server's own abort while its link is up
            interrupt=bool(runtime and (runtime.config.interrupt or (live.linked and runtime.config.server))),
            side_chat=side_key(record) if runtime and runtime.config.side_fork in ADAPTERS else None,
            fresh_start=bool(svc.fresh_starts and svc.fresh_starts.offered(record)),
            fork=_can_fork(svc, record, runtime, live),
            reconfigure=_can_reconfigure(svc, record, runtime, live),
        ),  # fmt: skip
        fork_of=record.fork_of,
        handoff_status=handoff_status,
        runtime_history=runtime_history,
        fresh_start=svc.fresh_starts.phase(record.id) if svc.fresh_starts else None,
        state=eff.state,
        state_source=eff.source,
        matched_rule=eff.matched_rule,
        needs_attention=eff.state in ATTENTION_STATES,
        pending=pending,
        last_message=None if live.conflict else live.last_message,
        auto_approve=record.auto_approve,
        can_auto_approve=not live.shared and bool(runtime and runtime.config.auto_approve_states),
        created_at=record.created_at,
        updated_at=max(activity, live.updated_at or activity),
        conversed_at=record.conversed_at,
    )


def _offered(svc: "SessionService", record: SessionRecord, runtime: "Runtime | None") -> bool:
    """A pane whose runtime runs its own server ([server]) offers its conversation while linked or about to be."""
    return bool(runtime and runtime.config.server and svc.linker and svc.linker.offers_conversation(record.id))


def _can_fork(svc: "SessionService", record: SessionRecord, runtime: "Runtime | None", live: object) -> bool:
    """Whether a new independent session can be forked from this live session's conversation."""
    if runtime is None or not runtime.config.can_fork or svc.is_concierge(record.id):
        return False
    linked_id = getattr(live, "linked_id", None)
    transcript = getattr(live, "transcript", None)
    return bool(record.agent_id or linked_id or agent_id_of(transcript, runtime.config.transcript))


def _has_options(runtime: "Runtime | None") -> bool:
    return bool(
        runtime and (runtime.config.permission_modes or runtime.config.model_args or runtime.config.effort_levels)
    )


def _can_reconfigure(svc: "SessionService", record: SessionRecord, runtime: "Runtime | None", live: object) -> bool:
    """Whether launch options or runtime can be changed mid-session."""
    if runtime is None or record.source != SessionSource.LAUNCHED or svc.is_concierge(record.id):
        return False
    can_switch = len(svc.runtimes) > 1
    if not _has_options(runtime) and not can_switch:
        return False
    linked_id = getattr(live, "linked_id", None)
    transcript = getattr(live, "transcript", None)
    has_agent = bool(record.agent_id or linked_id or agent_id_of(transcript, runtime.config.transcript))
    if has_agent:
        return bool(runtime.config.resume) or can_switch
    return (record.conversed_at is None and transcript is None) or can_switch
