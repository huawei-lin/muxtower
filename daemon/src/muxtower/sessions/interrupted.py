"""Sessions whose machine restarted under them: told apart from those that ended, kept, and started again.

A session is interrupted, not ended, when the tmux server it ran in is no longer there: another one runs on
its socket (the machine, or tmux, restarted), or none does and this daemon never saw its server alive (when
it did, the session was that server's last pane, and the server went with it). When it cannot tell, it
keeps the session. What starts
one again is kept from its start: the options it was started with (never its first prompt, never a
token) and the agent's own id for its conversation, resumed (`claude --resume <id>`, `codex resume <id>`)."""

from muxtower.agents.agy_files import valid_id
from muxtower.agents.agy_options import safe_options
from muxtower.errors import Conflict
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Runtime, RuntimeConfig
from muxtower.sessions.launch import effort_of, extra_args_of, mode_of, model_of
from muxtower.sessions.models import Capabilities, Session, StateSource
from muxtower.sessions.ports import SessionRecord
from muxtower.terminal.ports import PaneInfo

# Nothing runs: it can only be resumed (`/v1/recovery`) or removed (terminate).
# Nothing runs: it can be started again, or archived (its history kept: a recovery that failed is no reason
# to lose it).
STOPPED = Capabilities(
    screen=False, conversation=False, keys=[], resize=False, terminate=True, rename=False, archive=True
)


RECOVERY_OPTIONS = {"agy": (safe_options, valid_id)}


def _fork_flags(config: RuntimeConfig) -> tuple[set[str], set[str]]:
    """Value-taking and standalone flag tokens in `config.fork_args` (never replayed on later resume)."""
    with_value: set[str] = set()
    standalone: set[str] = set()
    tokens = config.fork_args
    for i, token in enumerate(tokens):
        if not token.startswith("-"):
            continue
        if "{agent_id}" in token:
            with_value.add(token.split("=", 1)[0])
        elif i + 1 < len(tokens) and "{agent_id}" in tokens[i + 1]:
            with_value.add(token)
        else:
            standalone.add(token)
    return with_value, standalone


def _prompt_flags(config: RuntimeConfig) -> tuple[set[str], set[str]]:
    """Value-taking flags used to deliver an initial prompt (never replayed on reconfigure/wake)."""
    with_value: set[str] = {"-i", "-p", "--prompt", "--print", "--prompt-interactive"}
    for i, arg in enumerate(config.prompt_args):
        if not arg.startswith("-") or arg == "--":
            continue
        if "{prompt}" in arg:
            with_value.add(arg.split("=", 1)[0])
        elif i + 1 < len(config.prompt_args) and "{prompt}" in config.prompt_args[i + 1]:
            with_value.add(arg)
    return with_value, set()


def _generic_launch_options(args: list[str], config: RuntimeConfig, *, drop_prompt: bool = False) -> list[str]:
    kept: list[str] = []
    takes_value = set(config.option_values)
    fork_value, fork_standalone = _fork_flags(config)
    drop_with_value = set(config.resume) | fork_value
    if drop_prompt:
        prompt_value, _ = _prompt_flags(config)
        drop_with_value |= prompt_value | {"-r", "--resume"}
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            break  # positional prompt follows
        if arg in drop_with_value or any(arg.startswith(f"{r}=") for r in drop_with_value if r.startswith("-")):
            i += 1 if "=" in arg else 2  # an earlier resume/fork/prompt: not replayed
            continue
        if arg in fork_standalone:
            i += 1  # standalone fork flag (--fork-session, --fork): never replayed on resume
            continue
        if not arg.startswith("-"):
            i += 1  # a prompt (or a subcommand): not sent again
            continue
        kept.append(arg)
        # Its value, when one follows (an option whose value is optional, a bare `--remote-control`, takes
        # no other option for it).
        if arg in takes_value and i + 1 < len(args) and not args[i + 1].startswith("-"):
            kept.append(args[i + 1])
            i += 1
        i += 1
    return kept


def launch_options(args: list[str], config: RuntimeConfig) -> list[str]:
    """The options among `args` (with the values they take), without a prompt or an earlier resume/fork."""
    if policy := RECOVERY_OPTIONS.get(config.processes or ""):
        return policy[0](args, config.option_values)
    return _generic_launch_options(args, config)


def user_launch_options(args: list[str], config: RuntimeConfig) -> list[str]:
    """Explicit owner-supplied launch options (reconfigure / sleeping wake): strips resume, fork, and
    prompt flags while preserving explicit permission modes and extra arguments."""
    return _generic_launch_options(args, config, drop_prompt=True)


def stored_options(args: list[str], config: RuntimeConfig, again: SessionRecord | None) -> list[str] | None:
    """Show the mode actually launched after a recovery policy has removed unsafe options."""
    if again and config.processes not in RECOVERY_OPTIONS:
        return again.launch_args
    return launch_options(args, config)


def resume_args(record: SessionRecord, config: RuntimeConfig, *, wake: bool = False) -> list[str]:
    """The arguments it is started again with: its options, then its conversation resumed when known.

    For unattended crash recovery (`wake=False`), `RECOVERY_OPTIONS` strips unsafe modes before replaying.
    For an explicit owner wake of a sleeping session (`wake=True`), the session's saved options (including
    permission mode and extra arguments) are preserved after validating the conversation id."""
    options = list(record.launch_args or [])
    if policy := RECOVERY_OPTIONS.get(config.processes or ""):
        clean, valid = policy
        if record.agent_id and not valid(record.agent_id):
            raise Conflict("invalid conversation id")
        options = user_launch_options(options, config) if wake else clean(options, config.option_values, replay=True)
    return [*options, *config.resume, record.agent_id] if record.agent_id and config.resume else options


def gone(record: SessionRecord, server: str | None, seen: str | None) -> str:
    """What became of a session whose pane is no longer listed: "ended" or "interrupted". `server` is the
    tmux server on its socket now, `seen` the one this daemon saw alive there since it started."""
    if record.server_id is None:
        return "interrupted"  # where it ran is not known: kept
    if server is not None:
        return "ended" if server == record.server_id else "interrupted"  # closed, or a new server
    # No server: the last pane of its server closed (the server went with it), or the machine restarted.
    return "ended" if seen == record.server_id else "interrupted"


def abnormal_exit(pane: PaneInfo, *, resumable: bool) -> bool:
    """Whether a dead pane ended abnormally (killed by a signal such as OOM SIGKILL, or a resumable agent
    exiting with a non-zero status), rather than a normal exit."""
    if not pane.dead:
        return False
    if pane.dead_signal is not None:
        return True
    return pane.dead_status is not None and pane.dead_status != 0 and resumable


def interrupted_view(
    record: SessionRecord,
    *,
    runtime: Runtime | None = None,
    concierge: bool = False,
    can_switch_runtime: bool = False,
    has_segments: bool = False,
) -> Session:
    cfg = runtime.config if runtime else None
    has_opts = bool(cfg and (cfg.permission_modes or cfg.model_args or cfg.effort_levels))
    can_reconfig = bool(record.sleeping and not concierge and (has_opts or can_switch_runtime))
    return Session(
        id=record.id, name=record.name, runtime=record.runtime, cwd=record.cwd, source=record.source,
        account_id=record.account.id if record.account else None,
        account=record.account.label if record.account else None,
        permission_mode=mode_of(record.launch_args, cfg) if cfg else None,
        model=model_of(record.launch_args, cfg) if cfg else None,
        effort=effort_of(record.launch_args, cfg) if cfg else None,
        extra_args=extra_args_of(record.launch_args, cfg) if cfg else [],
        tmux_socket=record.pane.socket,
        # Its conversation, read from where it is kept (its transcript, its agent's store) by its own id.
        capabilities=STOPPED.model_copy(
            update={"conversation": record.agent_id is not None or has_segments, "reconfigure": can_reconfig}
        ),
        state=AgentState.IDLE if record.sleeping else AgentState.UNKNOWN, sleeping=record.sleeping,
        state_source=StateSource.DEFAULT, matched_rule=None, needs_attention=False, pending=None, last_message=None,
        auto_approve=record.auto_approve, can_auto_approve=False, created_at=record.created_at,
        updated_at=record.activity_at or record.last_active_at or record.created_at,
        interrupted_at=record.interrupted_at,
        fork_of=record.fork_of, conversed_at=record.conversed_at,
    )  # fmt: skip
