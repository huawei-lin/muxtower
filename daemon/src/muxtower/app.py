"""FastAPI application factory: builds adapters and services, keeps them on app.state, starts loops."""

import asyncio
import logging
import socket
import sys
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI

from muxtower import __version__
from muxtower.agents.account_config import valid_accounts
from muxtower.agents.account_launch import AccountLaunch
from muxtower.agents.account_login.ports import LoginTerminal
from muxtower.agents.account_login.service import AccountLogins
from muxtower.agents.account_readers import AccountReaders
from muxtower.agents.accounts import signed_in
from muxtower.agents.home import agent_home, shipped_spec
from muxtower.agents.plugins import process_plugins
from muxtower.agents.processes import AgentProcesses
from muxtower.approval.auto import AutoApprover
from muxtower.approval.service import ApprovalService
from muxtower.asr.dictionary import DictionaryStore
from muxtower.attachments.store import AttachmentStore
from muxtower.auth.confirm import CliConfirmations
from muxtower.auth.failed import FailedTokens
from muxtower.auth.latch import LATCH_FILE, PairingLatch
from muxtower.auth.pairing import PairingService
from muxtower.auth.request_source import OwnAddresses
from muxtower.auth.requests import PairRequests
from muxtower.auth.routes import confirms
from muxtower.auth.stream_cookie import StreamCookieSigner
from muxtower.builders import (
    build_asr,
    build_remote_control,
    build_sources,
    build_summaries,
    build_token_service,
    first_usable,
    runtime_usable,
    summarizer_of,
    summarizing_runtimes,
)
from muxtower.chips.project_colours import ProjectColourStore
from muxtower.chips.project_order import ProjectOrderStore
from muxtower.chips.service import ChipGroupStore
from muxtower.concierge.default import offered
from muxtower.concierge.events_repository import SqliteConciergeEvents
from muxtower.concierge.launch import automatic, setting_hooks
from muxtower.concierge.lifecycle import retire_token
from muxtower.concierge.service import ConciergeService, overflow_text
from muxtower.concierge.store import CONCIERGE_FILES, FileConciergeStore
from muxtower.config import Settings, config_path
from muxtower.connection.service import ConnectionService, Listening
from muxtower.connection.tailscale import TailscaleCli
from muxtower.continuing.carry import CarryOver
from muxtower.continuing.place import continuing_runtime, look
from muxtower.continuing.ports import Place
from muxtower.continuing.repository import SqliteJobStore
from muxtower.continuing.service import Continuer
from muxtower.diagnostics.service import DiagnosticsService
from muxtower.errors import Conflict, Unavailable
from muxtower.hooks.file_events import HOOK_NOTES
from muxtower.inbox.firing import InboxWork
from muxtower.inbox.models import NewInboxItem
from muxtower.inbox.schedule import InboxSchedule
from muxtower.inbox.service import InboxService
from muxtower.inbox.store import InboxStore
from muxtower.inbox.todo import todo_tool
from muxtower.inbox.tools import InboxTools
from muxtower.infra.audit import AuditLog
from muxtower.infra.bus import EventBus
from muxtower.infra.db import Database
from muxtower.infra.install_key import InstallKey
from muxtower.infra.login_tmux import LoginTmux
from muxtower.infra.reaper import ProcfsReaper
from muxtower.infra.restart import Restarter, sweep_children
from muxtower.infra.tmux import TmuxCli
from muxtower.infra.watchdog import LoopWatchdog
from muxtower.lan.service import LanService
from muxtower.listen.service import ListenService
from muxtower.mcp.flag_tools import FlagTools
from muxtower.mcp.service import McpTools
from muxtower.net import ClientAddress
from muxtower.nodes import protocol as node_protocol
from muxtower.nodes.api import NodeApi
from muxtower.nodes.client import HubClient
from muxtower.nodes.direct import DirectAccess, app_origins, tailscale_url, usable
from muxtower.nodes.directory import HubDirectory
from muxtower.nodes.hub import Nodes
from muxtower.nodes.labels import MachineLabels
from muxtower.nodes.processes import NodeProcesses
from muxtower.nodes.repository import SqliteNodeRepository
from muxtower.nodes.source import NodeSource
from muxtower.nodes.store import HubStore
from muxtower.nodes.update import Updater, newer
from muxtower.notify import notices
from muxtower.notify.ended import EndedWatch
from muxtower.notify.repository import SqliteShownStore, SqliteSubscriptionRepository
from muxtower.notify.service import PushService
from muxtower.notify.webpush_sender import WebPushSender, subject
from muxtower.origins import OriginPolicy
from muxtower.playbook.service import PlaybookStore
from muxtower.recovery.idle import IdleSessions
from muxtower.recovery.resumable import archived_accounts
from muxtower.recovery.service import RecoveryService
from muxtower.runtimes.icons import RuntimeIcons
from muxtower.runtimes.marks_client import download
from muxtower.runtimes.model_discovery import ModelCatalog
from muxtower.runtimes.spec import PermissionNotify, Runtime, load_runtimes
from muxtower.runtimes.vendor_marks import Marks
from muxtower.search.index import SearchIndex
from muxtower.search.indexer import Indexer
from muxtower.search.service import SearchService
from muxtower.security.wiring import wire_incidents
from muxtower.serving import serve
from muxtower.sessions.archive import SessionArchive
from muxtower.sessions.archive_repository import SqliteArchiveRepository
from muxtower.sessions.archiving import Archiver
from muxtower.sessions.ended_bridges import EndedBridges
from muxtower.sessions.finding import StoredFinder
from muxtower.sessions.fork import ForkService
from muxtower.sessions.former_bridges import FormerBridges
from muxtower.sessions.fresh_start import FreshStartRepository, FreshStarts
from muxtower.sessions.held_repository import SqliteHeldInputs
from muxtower.sessions.launch_prefs import LaunchPrefsStore
from muxtower.sessions.launcher import Launcher
from muxtower.sessions.linking import Linker
from muxtower.sessions.marks import SessionMarks, SqliteMarksRepository
from muxtower.sessions.models import Session
from muxtower.sessions.monitor import Monitor
from muxtower.sessions.names import SessionNames
from muxtower.sessions.placement import Placements
from muxtower.sessions.ports import HeadlessStarter, LoopedSource, SessionSourcePort
from muxtower.sessions.reconfigure import ReconfigureService
from muxtower.sessions.repository import SqliteSessionRepository
from muxtower.sessions.segments import SessionSegmentStore
from muxtower.sessions.service import SessionConfig, SessionService
from muxtower.sessions.stopping import StopEscalation
from muxtower.sessions.titles import Titles
from muxtower.sessions.transcripts import Transcripts
from muxtower.sessions.turns import TurnWatcher
from muxtower.sessions.watches import SessionWatches
from muxtower.settings.service import SettingsService
from muxtower.shared.store import SharedStore
from muxtower.side_chat.cli import CliSideChatRunner
from muxtower.side_chat.repository import SqliteSideChatStore
from muxtower.side_chat.service import SideChatService
from muxtower.slash.service import SlashMemory
from muxtower.slash.store import SlashCommandStore
from muxtower.sources.remote_control.lineage_store import SqliteLineageStore, SqlitePlaceStore
from muxtower.sources.remote_control.ports import RemoteLoginIdentity
from muxtower.sources.remote_control.service import RemoteControlSource
from muxtower.subscriptions.wiring import wire_plan_usage
from muxtower.teams import placing
from muxtower.teams.remote_places import RemotePlaces
from muxtower.teams.renaming import ProjectRenames
from muxtower.teams.repository import SqliteTaskRepository, SqliteTeamRepository
from muxtower.teams.service import TeamService
from muxtower.teams.tasks import TaskService, corrected_text, stuck_text, undelivered_text
from muxtower.teamtrust.conversed import ConversedWatch
from muxtower.teamtrust.marks import TeamFolders, TeamMarks
from muxtower.teamtrust.service import TeamTrust
from muxtower.terminal.images import ImageDrop
from muxtower.terminal.ports import TmuxPort
from muxtower.terminal.service import TerminalService
from muxtower.terminal.session_frames import SessionFrames
from muxtower.terminal.typed_repository import SqliteTypedInputs
from muxtower.tokens.wiring import LocalTokens
from muxtower.triggers.models import Trigger
from muxtower.triggers.modes import StartModes, shipped_start_modes
from muxtower.triggers.service import TriggerService
from muxtower.triggers.store import TriggerStore
from muxtower.triggers.tools import TriggerTools
from muxtower.tts.service import TtsService
from muxtower.updates.wiring import wire_hub_installer, wire_update_check
from muxtower.usage.sampler import UsageSampler
from muxtower.writes.tracker import WriteTracker, Writing

logger = logging.getLogger("muxtower")
LAST_SHORT_HANDOVER = "0.1.350"  # Nodes through this version reject a long handover after clearing.
TEAM_TRUST_ASK_SECONDS = 2.0  # a node waits this long for its hub to say a session's team folders


async def _indexing(indexer: Indexer) -> None:
    """The search index's own thread (low priority), for as long as the daemon runs."""
    indexer.start()
    try:
        await asyncio.Event().wait()
    finally:
        indexer.stop()


def _log_crash(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and task.exception() is not None:
        logger.error("background task %s crashed", task.get_name(), exc_info=task.exception())


def create_app(
    settings: Settings,
    tmux: TmuxPort | None = None,
    run_loops: bool = True,
    remote_control: RemoteControlSource | None = None,
    sources: list[LoopedSource] | None = None,
    login_terminal: LoginTerminal | None = None,
) -> FastAPI:
    vendor_marks = Marks(settings.config_dir / "marks", download)
    runtimes = load_runtimes(
        settings.config_dir / "runtimes", vendor_marks.directory, managed=vendor_marks.read().hashes
    )
    accounts = valid_accounts(settings.accounts, runtimes, Path.home())
    db = Database(settings.db_path)
    tokens = build_token_service(settings, db)  # migrates the database first
    modes = {name: [m.info() for m in rt.config.permission_modes] for name, rt in runtimes.items()}
    # The app's changes, before anything reads them.
    labels = {name: rt.config.display_label for name, rt in runtimes.items()}
    shipped_triggers = shipped_start_modes({name: rt.config for name, rt in runtimes.items()})
    summarizers = {"off": "Off", **summarizing_runtimes(runtimes)}  # what summaries.provider may name
    concierge_rows = setting_hooks(runtimes, settings.concierge)
    hub_store = HubStore(settings.state_dir / "hub.json")

    def concierge_can_run(runtime: Runtime) -> bool:
        """Installed where tmux starts agents, and signed in: a runtime automatic picks for the concierge."""
        return sessions.tmux.finds(settings.tmux_socket, runtime.config.binary) and signed_in(runtime.config)

    def concierge_default() -> bool:
        """On a hub where a runtime that can host the concierge can run it (a fresh install's default; an upgraded
        hub has it set off, once: `upgrade_concierge_default`)."""
        return hub_store.load() is None and any(concierge_can_run(rt) for rt in runtimes.values() if automatic(rt))

    def is_usable(name: str) -> bool:
        return name in runtimes and runtime_usable(runtimes[name])

    feature_settings = SettingsService(
        settings, db, runtime_modes=modes, labels=lambda: labels,
        defaults={"triggers.start_mode": lambda: shipped_triggers, "concierge.enabled": concierge_default},
        choices={"summaries.provider": lambda: summarizers, **concierge_rows["choices"]},
        switch_on={"summaries.provider": lambda: first_usable(runtimes, summarizers)},
        hidden=concierge_rows["hidden"], label_of=concierge_rows["label_of"],
        usable={"summaries.provider": lambda: {"off", *(n for n in summarizers if is_usable(n))}},
        notes={f"launch.args.{name}": HOOK_NOTES[hook] for name, rt in runtimes.items()
               if (hook := rt.config.hooks) and hook in HOOK_NOTES},
        offers={"concierge.enabled": lambda service: offered(service, concierge_default)},
    )  # fmt: skip
    daemon_name = settings.name or socket.gethostname()
    bus = EventBus()
    sessions = SessionService(
        SqliteSessionRepository(db),
        tmux or TmuxCli(),
        runtimes,
        SessionConfig(settings.tmux_socket, settings.adopt_sockets, settings.local_url, settings.state_dir),
        AccountLaunch(accounts, daemon_name, Path.home()),
    )
    specs = {name: runtime.config for name, runtime in runtimes.items()}

    def home_of(name: str) -> Path | None:
        """Where a runtime's files are, by its spec (`agent_home`)."""
        spec = specs.get(name) or shipped_spec(name)
        return agent_home(spec) if spec else None

    remote_control = remote_control or build_remote_control(settings, home_of(RemoteControlSource.runtime))
    looped = build_sources(settings, home_of) if sources is None else sources
    every_source: list[SessionSourcePort] = [*([remote_control] if remote_control else []), *looped]
    # Links panes to their agent's session: Remote Control, transcript, name (one plugin per declaring runtime).
    shared_servers = {s.runtime for s in looped if s.shared}
    processes = AgentProcesses(process_plugins(specs, lambda runtime: runtime in shared_servers))
    assert sessions.accounts is not None
    account_logins = AccountLogins(
        sessions.accounts, specs, login_terminal or LoginTmux(), settings.account_login_timeout_seconds,
        settings.state_dir / "login-sockets",
    )  # fmt: skip
    account_readers = AccountReaders(sessions.accounts, specs)
    sessions.account_readers = account_readers
    monitor = Monitor(sessions, processes)
    sessions.only_open = monitor.only_open
    approvals = ApprovalService(sessions, monitor.guarded)
    attachments = AttachmentStore(settings.state_dir / "attachments", lambda: settings.attachments.max_mb * 1024 * 1024)
    terminal = TerminalService(sessions, monitor, ImageDrop(settings.state_dir / "images"), attachments)
    summaries = build_summaries(settings, db, runtimes)

    def summaries_changed(key: str, _value: object) -> None:
        """summaries.provider or .model changed: a new summarizer, swapped in at once (one assignment); a job
        already running finishes on the one it took. Off: none, and the summaries made stay served."""
        if key in ("summaries.provider", "summaries.model"):
            summaries.summarizer = summarizer_of(settings, runtimes)

    feature_settings.listeners.append(summaries_changed)
    summaries.language = lambda: settings.listen.language  # glasses and Read aloud speak the same language
    marks = SessionMarks(SqliteMarksRepository(db))
    transcripts = Transcripts()
    archive = SessionArchive(SqliteArchiveRepository(db), transcripts, lambda: settings.archive.hide_after_days)
    archive.transcript_key = sessions.transcript_key
    sessions.archived_accounts = lambda runtime, agent: archived_accounts(
        archive.repo.list(), runtime, agent, sessions.transcript_key(runtime)
    )
    dictionary_store = DictionaryStore(db)  # the voice dictionary: kept on this daemon (the hub)
    asr = build_asr(settings)
    asr.dictionary = dictionary_store.load  # read at each transcription: an edit applies at once
    if remote_control is not None:
        remote_control.archived = archive  # its archived forks, told apart once (`_place_archived`)
        remote_control.lineages = SqliteLineageStore(db)  # where its sessions came from: worked out once, kept
        remote_control.places = SqlitePlaceStore(db)  # where each last ran
    audit = AuditLog(db)
    # Daemons joined to this one (nodes): their sessions are one more source.
    nodes = Nodes(SqliteNodeRepository(db), bus)
    machine_labels = MachineLabels(db)  # the owner's labels for the machines, shown in place of their names
    nodes.removed.append(machine_labels.forget)
    if stale_labels := machine_labels.keep_only([daemon_name, *nodes.all()]):
        logger.info("forgot the labels of machines that are no more: %s", ", ".join(stale_labels))
    nodes.taken = lambda: {daemon_name.lower(), *(label.lower() for label in machine_labels.all().values())}
    icons = [rt.icon for rt in runtimes.values() if rt.icon]
    runtime_icons = nodes.icons = RuntimeIcons(icons)  # this daemon's runtimes' marks, and its nodes'
    node_sessions = NodeSource(nodes, lambda name: sessions.resolve_runtime(name).config.resume)
    node_processes = NodeProcesses(nodes)  # where the Remote Control sessions listed here run, if on a node
    processes.plugins.append(node_processes)
    directory = HubDirectory(
        sessions, terminal, approvals, every_source, summaries, daemon_name, processes,
        marks, transcripts, archive, sessions.default_accounts, nodes=node_sessions, node_processes=node_processes,
    )  # fmt: skip
    handoff_dir = settings.state_dir / "handoffs"
    segments = SessionSegmentStore(db, handoff_dir)
    segments.settle_interrupted_syncs()
    sessions.segments = segments
    directory.segments = segments
    transcripts.segments = segments
    monitor.input_lock = directory.input_lock
    terminal.submits.key = InstallKey(settings.state_dir / "typed_input_key", "the typed messages' key")
    terminal.submits.read_back(SqliteTypedInputs(db))
    directory.load_held(SqliteHeldInputs(db))  # the owner's held messages, read back before anything sends
    directory.steer_default = lambda: settings.sessions.steer
    shared = SharedStore(settings.state_dir / "shared", lambda: settings.attachments.max_mb * 1024 * 1024)
    directory.shared = shared  # files agents share (`share_file`), kept here for this daemon's sessions
    launcher = Launcher(directory, [s for s in looped if isinstance(s, HeadlessStarter) and s.headless], node_sessions)
    if run_loops:
        directory.folder_paths.warm_home()
    archiver = Archiver(directory, archive)
    stored_finder = StoredFinder(sessions.repo, archive, sessions.transcript_key)  # never-linked conversations
    directory.stored_finder = stored_finder
    sessions.find_agent = stored_finder.interrupted
    stored_finder.linked = lambda sid: sessions.linker is not None and sessions.linker.knew(sid)
    placements = Placements(directory, marks)
    # This daemon as a node of a hub, once it joined one (`muxtower pair --join`).
    recovery = RecoveryService(
        sessions, settings.recovery, lambda sid: isinstance(directory.source_of(sid), NodeSource),
        node_sessions.recover, archive, processes,
    )  # fmt: skip
    idle_sessions = IdleSessions(directory, recovery, monitor, settings.sessions.sleep_after_hours)
    directory.wake_for_input = idle_sessions.wake
    stored_finder.transcript = recovery.resumability.transcript
    recovery.node_online = node_sessions.online
    recovery.ask_node_resume = node_sessions.resume_archived
    recovery.send_input = terminal.send
    recovery.input_lock = directory.input_lock

    archive.can_fork_runtime = lambda rt: bool((r := sessions.runtimes.get(rt)) and r.config.can_fork)
    forker = ForkService(
        directory, archive, recovery, ask_node=node_sessions.fork, node_online=node_sessions.online,
        publish=bus.publish,
    )  # fmt: skip
    reconfigurer = ReconfigureService(
        directory,
        recovery,
        ask_node=node_sessions.reconfigure,
        node_online=node_sessions.online,
        segments=segments,
        handoff_dir=handoff_dir,
        summarizer=lambda: summaries.summarizer,
        publish=bus.publish,
    )
    idle_sessions.on_woke = reconfigurer.deliver_pending_wake_handoff
    usage = UsageSampler(
        daemon_name, settings.usage, lambda: list(monitor.timings),
        lambda sid: session.name if (session := directory.find(sid)) else None,
    )  # fmt: skip
    side_chat = SideChatService(directory, SqliteSideChatStore(db), CliSideChatRunner(), node_sessions.side_chat)
    directory.side_chat_clear = side_chat.store.clear
    node_api = NodeApi(directory, launcher, archiver, placements, audit, processes)
    node_api.side_chat = side_chat.local
    node_api.account_logins = account_logins
    node_api.usage_now = lambda: usage.current
    node_api.recover = recovery.recover
    node_api.resume_archived = recovery.resume
    node_api.fork = forker.fork
    node_api.reconfigure = reconfigurer.reconfigure
    node_api.settings = feature_settings
    node_api.tokens = tokens
    direct_url = usable(settings.public_url) or tailscale_url(settings.port)  # where the app reaches it itself
    hub = HubClient(
        hub_store, settings.hub.headers, node_api, monitor, bus,
        lambda: node_protocol.Hello(
            protocol=node_protocol.PROTOCOL, oldest=node_protocol.OLDEST, name=daemon_name, version=__version__,
            runtimes=launcher.runtimes(), platform=sys.platform, url=direct_url,
            default_folder=settings.sessions.folder(), home_folder=directory.folder_paths.home,
            accounts=sessions.account_infos(),
            icons=[node_protocol.IconFrame(svg=icon.svg.decode()) for icon in icons],
            launch_prefs=True,
        ),
        Updater(settings.hub.update),
    )  # fmt: skip
    # Each project's colour: given on the hub as it lists a project's session the first time; a node asks it.
    project_colours = ProjectColourStore(db)
    directory.told_at = lambda: bus.told_at("sessions")
    directory.listed = lambda found: None if hub_store.load() else project_colours.see_sessions(found)
    concierge_store = FileConciergeStore(settings.state_dir / "concierge.json", settings.state_dir / CONCIERGE_FILES)

    def concierge_wanted() -> bool | None:
        """`concierge.enabled` as the concierge goes by it (latched, M2): set (by the owner, an upgrade or the
        file), what it says; else the computed default, which only starts one (None: leave it as it is)."""
        if hub_store.load() is not None:
            return None  # a node: none started (its concierge tools are off), none ended by joining
        given, value, _by = feature_settings.explicit("concierge.enabled")
        return bool(value) if given else (True if value else None)

    concierge = ConciergeService(
        settings.concierge, sessions, directory, tokens, concierge_store, SqliteConciergeEvents(db),
        archiver.archive, __version__, available=concierge_can_run, wanted=concierge_wanted,
    )  # fmt: skip
    feature_settings.listeners.append(concierge.setting_changed)
    # A name the owner set is theirs; an unset one follows the default (`ConciergeStarts.launched_name`).
    concierge.starts.name_given = lambda: feature_settings.explicit("concierge.name")[0]
    if not concierge_wanted():  # off (as set, or by default): the device token a concierge before had goes, once
        retire_token(tokens, concierge_store, concierge_store.load())

    def permission_notify_of(runtime: str, mode_id: str | None) -> PermissionNotify:
        if not mode_id:
            return "always"
        spec = specs.get(runtime) or shipped_spec(runtime)
        if spec is None:
            return "always"
        for mode in spec.permission_modes:
            if mode.id == mode_id:
                return mode.permission_notify
        return "always"

    sender = WebPushSender(settings.state_dir, subject(settings.push_contact, settings.public_url))
    push = PushService(
        SqliteSubscriptionRepository(db),
        sender,
        directory,
        daemon_name,
        tokens.exists,
        SqliteShownStore(db),
        permission_notify=permission_notify_of,
    )
    plan_reader, plan_book = wire_plan_usage(
        settings, daemon_name, hub, nodes, node_api, feature_settings, push, remote_control, accounts, specs
    )
    update_check = wire_update_check(settings, db, hub_store, feature_settings)
    restarter = Restarter()
    hub_installer = wire_hub_installer(settings, db, update_check, hub_store, audit, restarter.request)
    monitor.after_tick = [
        directory.deliver_held,  # the owner's messages held for a dialog go in after it
        recovery.deliver_continues,  # auto-recovered busy sessions carry on once their prompt box is ready
        terminal.submits.check,  # a message typed and not sent gets its Enter again, else says so
    ]
    terminal.submits.input_lock = directory.input_lock
    sessions.prompt_submitted = terminal.submits.submitted

    teams = TeamService(directory, SqliteTeamRepository(db), transcript_of=directory.local.transcript_of)
    forker.teams = teams
    teams.ask_place = lambda node, cwd: node_sessions.call(node, "place", {"cwd": cwd}, 10.0)
    remote_places = RemotePlaces(teams, nodes)  # projects of sessions whose folder is on another machine
    writes = WriteTracker(lambda: settings.writes.window_minutes, teams.checkouts)
    nodes.screen_feed = monitor.screen_feed  # one numbering of screens, for the stream's patches
    names = SessionNames(db)  # every name a session went by: the rename dialog's suggestions
    sessions.names = directory.name_store = names
    teams.taken_over = names.inherit
    watches = SessionWatches(directory)  # sessions watching sessions (MCP watch_session)

    def gone(session_id: str) -> None:
        directory.input_ended(session_id)  # interrupted: its held messages stay for the owner
        writes.forget(session_id)
        watches.forget(session_id)

    def auto_approve_enabled(session_id: str) -> None:
        bus.publish(f"auto_approve:{session_id}", None)
        monitor.sessions_changed()

    sessions.gone = gone
    sessions.auto_approve_enabled = auto_approve_enabled
    # Panes linked to their agent's own server (`[server]`, `sessions/linking.py`); none until a runtime has one.
    linker = sessions.linker = Linker(
        sessions, sessions.tmux, lambda topic: bus.publish(topic, None), monitor.wake, news=bus.publish
    )
    sessions.stopping = StopEscalation(ProcfsReaper())  # does nothing for a runtime without `[stop] escalate`
    sessions.launch_defaults = lambda runtime: settings.launch.of(runtime)  # read each time: settings change
    sessions.launch_prefs = LaunchPrefsStore(db)
    sessions.model_catalog = ModelCatalog(on_change=lambda: bus.publish("sessions", None), enabled=run_loops)
    sessions.default_folder = lambda: settings.sessions.folder()
    directory.writing = Writing(writes, lambda sid: r.name if (r := sessions.repo.get(sid)) else None).of
    team_tasks = TaskService(teams, directory, SqliteTaskRepository(db))
    titles = directory.titles = Titles(directory)
    token_usage = LocalTokens(db, sessions, archive, lambda: settings.inbox.zone())  # each session's tokens
    directory.token_context, directory.token_detail = token_usage.service.context, token_usage.detail
    directory.model_in_use = token_usage.in_use
    monitor.model_logged = token_usage.service.wake
    fresh_starts = sessions.fresh_starts = FreshStarts(FreshStartRepository(db), sessions, bus.publish)
    directory.fresh_sender = lambda sid, sender: fresh_starts.repo.remember_sender(sid, sender, fresh_starts.clock())
    directory.older_fresh_start = lambda name: bool(
        (node := nodes.all().get(name)) and not newer(node.record.version, LAST_SHORT_HANDOVER)
    )

    def fresh_failed(sid: str, why: str) -> None:
        if sender := fresh_starts.repo.take_sender(sid, fresh_starts.clock()):
            team_tasks.bounce(sender, f"Fresh start of {sid} failed: {why}")

    push.fresh_failed = fresh_failed
    fresh_starts.send = lambda sid, body: directory.send_input(sid, body, fresh_start=True)
    fresh_starts.box_taken = directory.terminal.box_taken
    fresh_starts.resuming = lambda: archive.repo.holds().keys()
    directory.fresh_start_message = lambda: settings.fresh_start.message  # read each time: settings change

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        tasks: list[asyncio.Task[None]] = []
        watchdog = LoopWatchdog()
        try:
            await asyncio.to_thread(account_logins.sweep)
        except Unavailable as exc:  # a login is then refused; the daemon still starts
            logger.warning("account login folder: %s", exc)
        try:  # a launch whose wrapper never ran left its secrets on disk (`sessions/launch_files.py`)
            await asyncio.to_thread(sessions.sweep_leftovers)
        except OSError as exc:  # the next launch sweeps again; the daemon still starts
            logger.warning("launch files: %s", exc)
        if run_loops:
            if sessions.model_catalog is not None:
                sessions.model_catalog.warm([rt.config for rt in runtimes.values()])
            try:  # live panes linked before a restart link again (`sessions/linking.py`)
                await asyncio.to_thread(linker.relink)
            except OSError as exc:  # those panes run on their screen rules; the daemon still starts
                logger.warning("linked servers: %s", exc)
            watchdog.start(asyncio.get_running_loop())  # a blocked loop is logged with what blocks it
            loops = {
                "monitor": monitor.run_loop(bus, settings.tick_seconds),
                "push": push.run_loop(bus),
                "turns": TurnWatcher(directory.turn_finished).run_loop(bus, directory.list),
                "transcripts": transcripts.run_loop(bus, directory.transcript_paths),
                "auto-approve": AutoApprover(approvals, audit).run_loop(bus),
                "team-trust": team_trust.run_loop(bus),
                "conversed": ConversedWatch(sessions).run_loop(),
                "team-folders": team_marks.run_loop(),
                "team-tasks": team_tasks.run_loop(bus),
                "team-places": placing.run_loop(teams, bus),
                "remote-places": remote_places.run_loop(bus),
                "watches": watches.run_loop(bus),
                "titles": titles.run_loop(bus),
                "fresh-starts": fresh_starts.run_loop(),
                "tokens": token_usage.service.run_loop(bus, token_usage.kept),
                "stored-finds": asyncio.to_thread(stored_finder.backfill),  # once: those kept before it looked
                "usage": usage.run_loop(),
                "idle-sessions": idle_sessions.run(),
                "recovery": recovery.run_loop(bus),
                "search-index": _indexing(indexer),
                "listen": listen.run_loop(bus),
                "attachments": attachments.run_loop(),
                "shared": shared.run_loop(),
                "inbox": inbox_schedule.run_loop(),
                "plan-usage": plan_reader.run_loop(),
                "update-check": update_check.run_loop(),
                "update-runs": hub_installer.run_loop(),
                "lan": lan.run_loop(),
                "security-incidents": incidents.run_loop(),
            }

            def reply_of(session_id: str) -> str | None:
                session = directory.find(session_id)
                return session.last_message if session else None

            # Always: turning summaries on (a `now` setting) takes effect at once (`summaries_changed`).
            loops["summaries"] = summaries.run_loop(bus, reply_of, settings.summaries.eager)
            if concierge is not None:
                loops["concierge"] = concierge.run_loop(bus)
            if remote_control is not None:
                loops["continue-recovery"] = asyncio.to_thread(continuer.recover)  # once: runs a stop left
                loops["remote-control"] = remote_control.run_loop(bus, settings.remote_control.poll_seconds)
                loops["ended-bridges"] = EndedBridges(
                    directory, archiver, processes.ended_bridges, node_sessions.ended_bridges,
                    lambda: {name for name, node in nodes.all().items() if node.online},
                ).run_loop()  # fmt: skip
                loops["former-bridges"] = FormerBridges(
                    directory, remote_control.firsts, processes.carries, lambda: bus.publish("sessions", None),
                    node_sessions.carrying,
                ).run_loop()  # fmt: skip
            for source in looped:
                loops[source.loop_name] = source.run_loop(bus)
            loops["hub"] = hub.run_loop()
            for name, coro in loops.items():
                task = asyncio.create_task(coro, name=name)
                task.add_done_callback(_log_crash)
                tasks.append(task)
        if accounts:
            login_task = asyncio.create_task(account_logins.run_loop(), name="account-logins")
            login_task.add_done_callback(_log_crash)
            tasks.append(login_task)
        try:
            yield
        finally:
            lan.close()  # a backstop: the server closes LAN listeners as its shutdown starts
            watchdog.stop()
            for task in tasks:
                task.cancel()
            try:  # the open incident's latest counts (written at most every minute while it runs)
                await asyncio.to_thread(incidents.flush)
            except Exception:
                logger.exception("security incidents: could not write the open one at shutdown")
            await asyncio.to_thread(account_logins.close)
            await asyncio.to_thread(linker.close_all)
            forker.close()
            reconfigurer.close()
        for source in looped:
            source.close()
        if restarter.requested.is_set():  # about to exec: none of its own subprocesses left behind
            await asyncio.to_thread(sweep_children)

    app = FastAPI(title="muxtower", version="1", lifespan=lifespan)  # the API's (/v1): a release leaves the contract be
    joined = hub_store.load()
    allowed_origins = app_origins(settings.cors.allowed_origins, joined.url if joined else None)
    teams.changed = lambda: bus.publish("sessions", None)
    team_tasks.changed = lambda: bus.publish("sessions", None)  # the team diagram follows (activity)
    team_tasks.undelivered = lambda task, why: bus.publish(f"undelivered:{task.to_id}", undelivered_text(task, why))
    team_tasks.corrected = lambda task: bus.publish(f"undelivered:{task.to_id}", corrected_text(task))
    terminal.submits.proved = team_tasks.proved
    terminal.submits.stuck = lambda sid: bus.publish(f"undelivered:{sid}", stuck_text(sid))
    if concierge is not None:  # events it was never told, dropped past KEEP_UNTOLD: the owner told, once an episode
        concierge.overflowed = lambda sid, dropped: bus.publish(f"undelivered:{sid or ''}", overflow_text(dropped))
    mcp = McpTools(
        directory, launcher, concierge, daemon_name, lambda: list(nodes.all()), teams, team_tasks, archiver,
        forward=hub.team_tool, watches=watches, forker=forker,
    )  # fmt: skip
    mcp.session_tools.may_escalate = lambda: settings.launch.agents_may_escalate
    mcp.session_tools.agent_started = lambda: settings.notify.agent_started
    mcp.session_tools.audit = audit
    mcp.session_tools.labels = machine_labels
    directory.labels = machine_labels
    mcp.session_tools.starting = push.starting
    # Sessions that end on their own just after the owner said no, or at a trust prompt: the owner is told.
    ended = EndedWatch(bus.publish)
    directory.declined = ended.declined
    sessions.vanished = nodes.vanished = ended.vanished
    mcp.share.audit = audit
    mcp.share.changed = lambda _: bus.publish("sessions", None)  # unread now, as after a finished reply
    mcp.session_tools.resume_archived = recovery.resume
    mcp.session_tools.tasks = team_tasks
    tts = TtsService(lambda: settings.tts, settings.state_dir)
    listen = ListenService(
        directory, lambda: summaries.summarizer, lambda: settings.listen.rounds, lambda: settings.listen.max_per_day,
        lambda: settings.listen.language, lambda: settings.listen.prompt,
    )  # fmt: skip
    listen.tts = tts  # a summary's voice made with it, ready when the phone asks
    search_index = SearchIndex(settings.state_dir / "search.db")  # its own file: never locks muxtower.db

    def full_text() -> bool:  # auto: on, except on a node (turned on there from its settings)
        chosen = settings.search.full_text
        return chosen == "on" or (chosen == "auto" and hub_store.load() is None)

    indexer = Indexer(search_index, directory, archive, full_text)
    search = SearchService(search_index, directory, full_text, node_sessions)
    search.indexer = indexer
    node_api.search = search.local
    node_api.search_status = lambda: search.status().model_dump(mode="json")
    playbook = PlaybookStore(db)  # the owner's team playbook: kept here when this daemon is the hub
    # Fresh start's handover leaves out the line naming read_playbook where the project has none; only a hub knows.
    directory.has_playbook = lambda project: hub_store.load() is not None or bool(playbook.effective(project))
    triggers = TriggerStore(db)  # outside events that reach an agent (`triggers/`): kept on the hub
    # A session whose agent's trigger waits for the owner's approval needs them: listed so, until it is decided.
    directory.trigger_asks = triggers.asks
    directory.active_triggers = triggers.active_for
    triggers.changed = lambda: bus.publish("sessions", None)
    chip_groups, project_order = ChipGroupStore(db), ProjectOrderStore(db)
    # The owner's Inbox: kept on the hub, its due dates acted on by the hub's own loop (`inbox/`).
    inbox_store = InboxStore(db)
    inbox = InboxService(db, inbox_store, lambda: settings.inbox, teams, directory, team_tasks, audit)
    todo = todo_tool(inbox, hub.team_tool)
    mcp.tools[todo.name] = todo
    inbox_work = InboxWork(inbox)
    inbox_work.notify = push.notify_inbox
    inbox_work.concierge = lambda: concierge.session_id if concierge is not None else None
    if concierge is not None:  # its hooks keep it to muxtower's tools however it is started
        guarded = concierge
        sessions.is_concierge = lambda sid: guarded.session_id == sid
        sessions.muxtower_tools = lambda: [
            *(t.name for t in mcp.tools.values() if not t.sessions_only),
            *mcp.concierge_tools,
        ]
        # Its agent not the version its confinement was checked on: one Inbox item for the owner, a version.
        guarded.starts.unverified = lambda text: inbox.add(NewInboxItem(text=text), "muxtower")
    inbox_schedule = InboxSchedule(inbox_work, lambda: hub_store.load() is None)

    # When each of the daemon's own notices is settled, so a push names it for its notification to go.
    push.notices = {
        "plan_usage": notices.plan_usage(plan_book.limited),
        "recovery": notices.recovery(lambda: len(recovery.interrupted())),
        "inbox": notices.inbox(inbox_store.get),
        "trigger": notices.trigger(triggers.by_name),
        "trigger_approval": notices.trigger_approval(triggers.by_name),
        "fresh_start": notices.fresh_start(lambda sid: directory.find(sid) is not None),
        "ended": notices.ended(),
        "team_trust": notices.fresh_start(lambda sid: directory.find(sid) is not None),  # news, as a fresh start's
        "undelivered": notices.ended(),  # news: settled once old
    }
    if remote_control is not None:
        push.notices["login"] = notices.login(lambda: remote_control.login_expired)

    def inbox_changed() -> None:
        inbox_schedule.wake()
        bus.publish("inbox", None)

    inbox.changed = inbox_changed
    # Bursts of failed credentials, told as one incident (`security/`): counted by serving.py's middleware.
    incidents, security_events = wire_incidents(
        db, audit, inbox_store, inbox_changed, lambda *told: push.notify_inbox(*told), daemon_name,
        lambda: hub_store.load() is not None,
        nodes, node_api,
    )  # fmt: skip

    def tell_owner(title: str, text: str) -> int:
        """One Inbox item for the owner, and a push about it (settled once it is done)."""
        item = inbox.add(NewInboxItem(text=text), "muxtower")
        push.notify_inbox(title, text, item.id)
        return item.id

    def settle(item_id: int) -> None:
        item = inbox.get(item_id)
        inbox.patch(item_id, {"status": "done", "if_version": item.version}, "muxtower")

    # What the muxtower command asks that a device confirms, once one was ever paired here (`auth/latch.py`).
    pairing_latch = PairingLatch(
        settings.state_dir / LATCH_FILE, lambda: confirms(tokens), lambda: audit.ever("paired")
    )
    pairing = PairingService(db, tokens, settings.pairing, daemon_name)
    # Pairing by request: a device paired here allows it, and its code here is made by that device.
    pair_requests = PairRequests(
        settings.pairing.requests, lambda: confirms(tokens) > 0,
        lambda device: pairing.create_code(device).code, daemon_name,
    )  # fmt: skip
    cli_confirmations = CliConfirmations(tell_owner, settle, lambda: bus.publish("inbox", None))
    # LAN mode follows the network once `muxtower serve` attaches its server (`lan/`); its keys: the file only.
    lan = LanService(
        settings.config_file or config_path(), settings.port, settings.state_dir, tell_owner,
        inbox_changed=lambda: bus.publish("inbox", None),
    )  # fmt: skip
    flags = FlagTools(directory, lambda: bus.publish("sessions", None))
    mcp.concierge_tools = {t.name: t for t in [*InboxTools(inbox).tools(), *flags.tools()]}
    mcp.is_node = lambda: hub_store.load() is not None

    def versions_here() -> str:
        """muxtower's version here and on each node joined here (MCP `versions`, for an agent's own token)."""
        role = "a node" if hub_store.load() is not None else "the hub"
        lines = [f"{daemon_name} ({role}, this machine): {__version__}"]
        for node in nodes.infos():
            older = f", older than this hub's {node.update}" if node.update else ""
            lines.append(f"{node.name}: {node.version or 'unknown'} ({'online' if node.online else 'offline'}{older})")
        return "\n".join(lines)

    mcp.versions_here = versions_here
    # Team trust (`teamtrust/`): the hub keeps the team folders; the daemon that runs a session decides on its dialog.
    team_folders = TeamFolders(db)
    team_marks = TeamMarks(
        team_folders, directory, lambda session: teams.member(session).project, sessions.runtimes.get, archive.repo,
        sessions.transcript_key, active=lambda: hub_store.load() is None,
    )  # fmt: skip

    def team_trust_folders(session_id: str) -> dict[str, Any] | None:
        if hub_store.load() is None:
            return team_marks.answer(session_id)
        found = hub.ask("team_trust", {"op": "folders", "session_id": session_id}, TEAM_TRUST_ASK_SECONDS)
        return found if isinstance(found, dict) else None

    def team_trusted(session_id: str, folder: str, project: str) -> None:
        told = {"folder": folder, "project": project}
        if hub_store.load() is None:
            bus.publish(f"team_trusted:{session_id}", told)
        else:
            hub.ask("team_trust", {"op": "trusted", "session_id": session_id, **told}, TEAM_TRUST_ASK_SECONDS)

    team_trust = TeamTrust(approvals, audit, team_trust_folders, team_trusted, lambda topic: bus.publish(topic, None))
    teams.renames = ProjectRenames(
        db,
        {"chip-groups": chip_groups, "project-order": project_order, "project-colours": project_colours,
         "playbook": playbook, "triggers": triggers, "inbox": inbox, "team-trust": team_folders},
        lambda topic: bus.publish(topic, None),
    )  # fmt: skip
    resumes_with = continuing_runtime(sessions.runtimes, log=True)  # None: Continue in terminal is off

    def look_up(node: str | None, remote_id: str | None, agent_id: str | None, cwd: str | None) -> Place:
        if node is not None:
            return node_sessions.claude_conversation(node, remote_id, agent_id, cwd)
        if (runtime := resumes_with) is None:
            raise Conflict("Continue in terminal is off here: no one runtime continues Remote Control")
        return look(
            processes, remote_id, agent_id, sessions.continuation_accounts(runtime), cwd,
            lambda folder, agent: sessions.preflight_resume(runtime, folder, agent),
            sessions.transcript_key(runtime), runtime=runtime,
        )  # fmt: skip

    continuer = Continuer(directory, remote_control, launcher, SqliteJobStore(db), look_up, audit)
    continuer.runtime = resumes_with
    if remote_control is not None and isinstance(remote_control.port, RemoteLoginIdentity):
        continuer.source_email = remote_control.port.login_email
    continuer.is_node = lambda machine: machine in nodes.all()
    continuer.online = node_sessions.online
    carry = CarryOver(sessions.repo, marks, teams, chip_groups, lambda topic: bus.publish(topic, None))

    def reaim_triggers(old: str, new: str) -> None:
        """Continued in a terminal (done): the triggers its agent made go on with the pane session."""
        for t in triggers.reaim(old, new):
            audit.record("continue", "trigger_reaim", t.id, f"{t.name} {old} → {new}")

    carry.reaim = reaim_triggers
    continuer.carry = carry
    continuer.changed = lambda: bus.publish("sessions", None)
    directory.continuing = continuer.offer
    trigger_service = TriggerService(
        triggers, team_tasks, mcp.session_tools.start_as,
        lambda sid: (s := directory.find(sid)) is not None and s.archived_at is None, push.notify_trigger,
    )  # fmt: skip
    start_modes = StartModes(
        lambda: {name: rt.config for name, rt in sessions.runtimes.items()},
        lambda: shipped_triggers if settings.triggers.start_mode is None else settings.triggers.start_mode,
        lambda runtime: settings.launch.of(runtime)[0], lambda: settings.launch.agents_may_escalate,
    )  # fmt: skip
    trigger_service.modes = start_modes

    # An agent's own triggers, kept on the hub (a node's are asked of it), each waiting for the owner's approval.
    def ask_owner(trigger: Trigger, who: str) -> None:
        push.notify_trigger_approval(
            trigger.name, f"Approve trigger {trigger.name}?", f"{who}: {trigger.instruction}", trigger.origin.session_id
        )

    def settle_triggers(session_id: str) -> None:
        """A session archived: the triggers its agent made that still wait are rejected, which settles their
        notices too. Its approved ones stay: a firing then fails to deliver, logged."""
        for t in triggers.settle_archived(session_id):
            audit.record("archive", "trigger_reject", t.id, f"{t.name} (its session was archived)")

    archiver.archived = settle_triggers
    archiver.keep_child = continuer.continuing
    archiver.child_archived = lambda child_id, starter_id: audit.record(
        "archive", "archive_child", child_id, f"starter {starter_id} was archived"
    )
    told_of_list = directory.listed
    seen_active: set[str] = set()
    seen_lock = threading.Lock()

    def listed(found: list[Session]) -> None:
        """Also a fallback for a session archived where it runs (a node's own daemon, never through this hub's
        Archiver): listed archived, the triggers its agent made that still wait are rejected; once (asks: none).
        Never one being continued in a terminal: listed archived from before its archive until it is done, and
        its triggers go on with the pane then (`reaim`), or stay for Retry."""
        if told_of_list is not None:
            told_of_list(found)
        newly_archived: list[str] = []
        with seen_lock:
            for s in found:
                if s.archived_at is None:
                    seen_active.add(s.id)
                elif s.id in seen_active:
                    seen_active.discard(s.id)
                    newly_archived.append(s.id)
        for s in found:
            if s.archived_at is not None and triggers.asks(s.id) and not continuer.continuing(s.id):
                settle_triggers(s.id)
        for sid in newly_archived:
            if not continuer.continuing(sid) and marks.started_by(sid):
                threading.Thread(target=archiver.archive_children, args=(sid,), daemon=True).start()

    directory.listed = listed
    trigger_tools = TriggerTools(triggers, team_tasks, audit, ask_owner, hub.team_tool)
    mcp.tools.update({t.name: t for t in trigger_tools.tools()})
    if (team_tools := getattr(mcp, "team_tools", None)) is not None:
        team_tools.playbook = playbook
        team_tools.machines = lambda: [
            (machine_labels.shown(daemon_name), settings.sessions.folder()),
            *((machine_labels.shown(n.name), n.default_folder) for n in nodes.infos()),
        ]
    connection = ConnectionService(
        Listening(settings.host, settings.port, settings.extra_hosts, lan.guards), TailscaleCli(),
        lambda who, what, detail: audit.record(who, what, detail=detail),
    )  # fmt: skip
    client_address = ClientAddress(settings.trusted_proxies)
    state = dict(
        settings=settings, daemon_name=daemon_name, machine_labels=machine_labels, tokens=tokens,
        origins=OriginPolicy(allowed_origins), bus=bus,
        sessions=sessions, monitor=monitor, directory=directory, remote_control=remote_control,
        idle_sessions=idle_sessions,
        placements=placements, archiver=archiver, forker=forker, reconfigurer=reconfigurer,
        launcher=launcher, nodes=nodes, hub=hub,
        summaries=summaries,
        concierge=concierge, teams=teams, remote_places=remote_places, team_tasks=team_tasks, usage=usage,
        plan_book=plan_book, plan_reader=plan_reader, recovery=recovery, writes=writes, continuer=continuer,
        watches=watches, update_check=update_check, hub_installer=hub_installer, restarter=restarter,
        token_usage=token_usage,
        direct=DirectAccess(nodes, node_sessions.call), feature_settings=feature_settings,
        chip_groups=chip_groups, project_order=project_order, playbook=playbook,
        team_marks=team_marks, team_trust=team_trust,
        project_colours=project_colours, runtime_icons=runtime_icons, vendor_marks=vendor_marks,
        inbox=inbox, inbox_work=inbox_work, inbox_schedule=inbox_schedule,
        incidents=incidents, security_events=security_events,
        side_chat=side_chat,
        slash_memory=SlashMemory(
            SlashCommandStore(db), InstallKey(settings.state_dir / "slash_command_key", "the slash commands' key")
        ),
        search=search, indexer=indexer, listen=listen, tts=tts,
        triggers=triggers, trigger_service=trigger_service,
        account_logins=account_logins, node_sessions=node_sessions, mcp=mcp, asr=asr, asr_dictionary=dictionary_store,
        diagnostics=DiagnosticsService(settings.state_dir / "diagnostics"),
        terminal=terminal, approvals=approvals, audit=audit, push=push,
        pairing=pairing, pair_requests=pair_requests, own_addresses=OwnAddresses(),
        pairing_latch=pairing_latch, cli_confirmations=cli_confirmations, tell_owner=tell_owner, lan=lan,
        connection=connection, session_frames=SessionFrames(),
        stream_cookies=StreamCookieSigner(settings.state_dir), client_address=client_address,
        failed_tokens=FailedTokens(client_address, settings.failed_tokens),
    )  # fmt: skip
    for key, value in state.items():
        setattr(app.state, key, value)

    serve(app, settings, allowed_origins, daemon_name)
    return app
