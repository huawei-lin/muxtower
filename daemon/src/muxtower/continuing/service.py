"""Continue in terminal: a Remote Control session only (Claude's desktop app, claude.ai) goes on in a muxtower
pane on the machine it ran on, driven as the owner (typed into the pane) instead of as an unattested Remote
Control peer, whose outward actions Claude refuses and whose messages wait for Deliver in the desktop app.

1. It must run on this daemon's machine or a linked node that is online (not in Anthropic's cloud), have its
   transcript there, be between turns, and its resume must pass there every check the launch makes (its folder,
   tmux, the binary, the login, the transcript in the login folder the launch uses: `Place.checked`), before
   anything is archived (`blocked`); a node too old to check is refused, never archived on hope. While the Claude
   app has it open, the owner is told to close it there first, or to archive and wait (`wait_for_app`).
2. It is kept first (`keeping.py`: its archived entry, so it is never gone), then closed in the Claude app:
   archived on the Claude account (as Archive does), read back so; if that fails or cannot be read back, nothing
   is started. Never two live copies writing one transcript: it is started only once no process on its machine
   has the conversation open any more (the desktop app lets go: waited for while it holds it, `LET_GO_SECONDS`).
3. It is resumed in a pane there, in its folder (`claude --resume <conversation>`), by the normal launcher.
4. The Remote Control entry folds into the pane session (`carry.py`): one session, its name, project, role,
   note, chips and read state kept. The pane runs with Remote Control, as every pane does, so the Claude apps
   show it again, now as this pane's session (the owner can still follow it there; owner's choice, 0.1.216).

Each run is kept (`Job`): a second click while it runs, or after, starts nothing again; a pane that did not
start is said so and started again on the next POST (Retry, offered on its archived entry), its conversation safe
in its transcript, its archived entry kept with a note saying why. A daemon stopped mid-run leaves it untouched or
archived and kept: `recover` settles each unfinished run at the next start."""

import logging
import threading
import time
from collections.abc import Callable

from muxtower.continuing.keeping import Keeping
from muxtower.continuing.login import check_login
from muxtower.continuing.models import Continuation, ContinueStep
from muxtower.continuing.ports import Job, JobStore, Place
from muxtower.errors import Conflict, Invalid, NotFound, Unavailable
from muxtower.infra.audit import AuditLog
from muxtower.runtimes.models import AgentState
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.endable import CLOUD
from muxtower.sessions.launcher import Launcher
from muxtower.sessions.models import CreateSession, Session
from muxtower.sessions.name_rules import cleaned
from muxtower.sessions.ports import SessionSource
from muxtower.sources.remote_control.service import RemoteControlSource

logger = logging.getLogger("muxtower.continuing")

DESKTOP = "claude-desktop"  # the entrypoint of the Claude desktop app's Claude Code: it lets go once archived
READ_BACKS = 3  # reads of Remote Control, a second apart, before its archive counts as not done
# How long the Claude app's process has, once archived, to close the conversation: waited for only while a process
# still holds it, then Retry (from its archived entry). Bounded: the POST that runs it waits as long.
LET_GO_SECONDS = 90.0
FAILED = (Conflict, Invalid, NotFound, Unavailable)  # what a step may fail with (the rest is a bug: logged)

# Looks a conversation up where it runs, and checks its resume there: (node or None for here, remote id,
# conversation id, folder it starts in when known) → Place.
Looker = Callable[[str | None, str | None, str | None, str | None], Place]


class Continuer:
    def __init__(
        self, directory: SessionDirectory, remote: RemoteControlSource | None, launcher: Launcher,
        store: JobStore, look: Looker, audit: AuditLog,
    ) -> None:  # fmt: skip
        self.directory, self.remote, self.launcher = directory, remote, launcher
        self.store, self.look, self.audit = store, look, audit
        self.keeping = Keeping(directory)
        # What its conversations are resumed with (`place.continuing_runtime`); None: the feature is off.
        self.runtime: str | None = None
        self.is_node: Callable[[str], bool] = lambda _: False  # a machine name that is a node of this hub
        self.source_email: Callable[[], str | None] = lambda: None
        self.online: Callable[[str], bool] = lambda _: False
        self.carry: Callable[[Job, Session], None] = lambda job, started: None  # `carry.py`
        self.changed: Callable[[], None] = lambda: None  # the lists follow each step
        self.sleep: Callable[[float], None] = time.sleep
        # Runs a run in the background (a thread; tests run it at once).
        self.spawn: Callable[[Callable[[], None]], None] = lambda run: threading.Thread(
            target=run, name="continue-in-terminal", daemon=True
        ).start()
        self._runs: set[str] = set()  # the ones running now
        self._guard = threading.Lock()
        self._retryable: set[str] | None = None  # closed, failed to start: Retry offered on its archived entry

    # --- reading ------------------------------------------------------------------------------

    def continuing(self, session_id: str) -> bool:
        """A Continue in terminal of it is not over: running, or stopped short of done (failed: Retry may still
        start it). Its archived entry is kept from before the archive until then (`keeping.py`), so it is no
        archive that will not go on."""
        if session_id in self._runs or session_id in self._retryables():
            return True
        job = self.store.get(session_id)
        return job is not None and job.step != ContinueStep.DONE

    def check(self, session_id: str) -> Continuation:
        """Blocking (a node may be asked). How far a run got, or whether one can start (and if not, why)."""
        if job := self.store.get(session_id):
            listed = self.remote is not None and self.remote.owns(session_id)
            kept = self.keeping.kept(session_id) and self.directory.archive_store is not None
            if job.step != ContinueStep.FAILED or job.closed or not listed or kept:  # else: checked afresh
                return _view(job)
        session = self.directory.get(session_id)
        reason, found = self.blocked(session)
        login_notice = app_open = None
        if found:
            _, place = found
            app_open = _app_open_notice(place, session.machine or self.directory.hub_name)
            try:
                login_notice = check_login(
                    self.source_email(),
                    place.login_email,
                    place.login_label,
                    session.machine or self.directory.hub_name,
                )
            except Conflict as exc:
                return Continuation(
                    step=ContinueStep.BLOCKED, reason=str(exc), machine=session.machine, conflict=exc.response
                )
        return Continuation(
            login_notice=login_notice,
            app_open=app_open,
            step=ContinueStep.BLOCKED if reason else ContinueStep.READY,
            reason=reason,
            machine=session.machine,
        )

    def _where(self, session: Session) -> tuple[str | None, str | None]:
        """(why not, node): the machine it runs on, reachable from here."""
        if (
            self.remote is None or session.source != SessionSource.REMOTE_CONTROL or session.archived_at
            or not self.remote.owns(session.id)
        ):  # fmt: skip
            return "Only a session open in the Claude app or on claude.ai can be continued in a terminal", None
        machine = session.machine
        if machine == CLOUD:
            return "It runs in Anthropic's cloud (claude.ai): there is no machine of yours to continue it on", None
        if not machine or machine.startswith("env "):
            return "It runs on a machine muxtower does not know: link that computer to this hub first", None
        if session.on_host or machine == self.directory.hub_name:
            return None, None
        if not self.is_node(machine):
            return f"{machine} is not linked to this hub: link it first", None
        if not self.online(machine):
            return f"{machine} is offline: it can be continued once muxtower there is back", None
        return None, machine

    def offer(self, session: Session) -> tuple[bool, str | None]:
        """Whether it is a session to offer this for, and why it cannot be now, by what is known without asking
        anything (its transcript is looked for when asked: `check`). For every listing. An archived one is offered
        when its continue was closed but did not start (Retry)."""
        if session.archived_at:
            return session.source == SessionSource.REMOTE_CONTROL and session.id in self._retryables(), None
        if self.remote is None or self.runtime is None or session.source != SessionSource.REMOTE_CONTROL:
            return False, None
        if not self.remote.owns(session.id):
            return False, None
        return True, self._now(session)[0]

    def _now(self, session: Session) -> tuple[str | None, str | None]:
        """(why not, node): where it runs, and that it is between turns."""
        reason, node = self._where(session)
        if not reason and (session.state == AgentState.BUSY or session.needs_attention or session.pending):
            reason = "Wait until it's idle: it is in the middle of a turn"
        return reason, node

    def blocked(self, session: Session) -> tuple[str | None, tuple[str | None, Place] | None]:
        """Blocking (a node may be asked). Why it cannot be continued now, else (node, its conversation)."""
        reason, node = self._now(session)
        if reason:
            return reason, None
        try:
            place = self.look(node, session.id, None, None)
        except Invalid as exc:  # a node that knows no `claude_conversation`
            return f"{session.machine} cannot do this yet: update muxtower there ({exc})", None
        except (Conflict, Unavailable) as exc:
            return f"{session.machine} did not answer: {exc}", None
        if (why := _place_reason(place, str(session.machine))) is not None:
            return why, None
        return None, (node, place)

    # --- the run ------------------------------------------------------------------------------

    def run(self, session_id: str, actor: str, wait_for_app: bool = False) -> Continuation:
        """Blocking only for what is checked before anything is done (a node may be asked); the run itself goes on
        in the background (`spawn`) and is followed by `check`: the answer is how far it got (`closing`,
        `starting`), at once, so no proxy in front times it out. A run already going, or done, is said as it is
        (nothing done twice); one that failed starts again where it stopped. Conflict: it cannot be continued
        (`blocked`), or the Claude app has it open and `wait_for_app` is not set, and nothing was done."""
        with self._guard:
            if session_id in self._runs:  # a second click while it runs
                job = self.store.get(session_id)
                return _view(job) if job else Continuation(step=ContinueStep.CLOSING)
            self._runs.add(session_id)
        try:
            job = self._prepare(session_id, wait_for_app)
        except BaseException:
            with self._guard:
                self._runs.discard(session_id)
            raise
        if job.step == ContinueStep.DONE:
            with self._guard:
                self._runs.discard(session_id)
            return _view(job)

        def go() -> None:
            try:
                self._go(job, actor)
            except Exception:  # a bug: logged; the run is settled by `recover` at the next start
                logger.exception("continuing %s: the run stopped", session_id)
            finally:
                with self._guard:
                    self._runs.discard(session_id)

        self.spawn(go)
        found = self.store.get(session_id)
        return _view(found or job)

    def _prepare(self, session_id: str, wait_for_app: bool) -> Job:
        """What is checked before the run goes to the background: a new run's every check (`_begin`); one tried
        again before it was closed, its start checked again on its machine. Saved at the step it goes on from."""
        job = self.store.get(session_id)
        if job is not None and job.step == ContinueStep.DONE:
            return job
        if job is None:
            return self._begin(session_id, wait_for_app)
        if not job.closed:
            self._recheck(job, wait_for_app)
        job.step, job.reason, job.conflict = (
            ContinueStep.STARTING if job.closed else ContinueStep.CLOSING, None, None,
        )  # fmt: skip
        self._save(job)
        return job

    def _recheck(self, job: Job, wait_for_app: bool) -> None:
        """A run tried again before it was closed, through the same gate as a first run (`blocked`: between turns,
        where it runs, its start checked there), on Remote Control's view of it read now, never its archived
        entry. One Remote Control reads as archived already is not archived again (`_go`): nothing to gate."""
        assert self.remote is not None
        try:
            if self.remote.closed(job.remote_id):
                return
        except FAILED as exc:
            raise Conflict(f"Remote Control did not answer: {exc}") from exc
        if not self.remote.owns(job.remote_id):  # active there, not listed yet (a poll away): nothing is done
            raise Conflict("Remote Control does not list it at the moment: try again shortly")
        self.remote.refresh(job.remote_id)  # what it does now, not at the last poll
        reason, found = self.blocked(self.directory.live(job.remote_id))
        if reason or found is None:
            raise Conflict(reason or "it cannot be continued in a terminal")
        _, place = found
        if not wait_for_app and (open_there := _app_open(place, job.machine)):
            raise Conflict(open_there)

    def _go(self, job: Job, actor: str) -> None:
        """Blocking: the run, in the background. Closed (unless Remote Control reads it so already), then started."""
        if not job.closed:
            try:
                if not self._ensure_kept(job):
                    self._close(job)
            except FAILED as exc:
                self._failed(job, actor, f"Could not close it in the Claude app: {exc}. Nothing was started.")
                return
        self._start(job, actor)

    def _begin(self, session_id: str, wait_for_app: bool) -> Job:
        if self.remote is not None and self.remote.owns(session_id):
            self.remote.refresh(session_id)  # what it does now, not at the last poll
        session = self.directory.get(session_id)
        reason, found = self.blocked(session)
        if reason or found is None:
            raise Conflict(reason or "it cannot be continued in a terminal")
        node, place = found
        assert place.agent_id is not None
        if not wait_for_app and (open_there := _app_open(place, session.machine or self.directory.hub_name)):
            raise Conflict(open_there)
        source_email = self.source_email()
        login_notice = check_login(
            source_email, place.login_email, place.login_label, session.machine or self.directory.hub_name
        )
        job = Job(
            session.id, session.machine or "", node, place.cwd or session.cwd or "", place.agent_id, session.name,
            session.unread, ContinueStep.CLOSING, source_email=source_email, login_notice=login_notice,
        )  # fmt: skip
        if not job.cwd:
            raise Conflict(f"Its folder on {job.machine} is not known")
        self._save(job)
        # Kept before anything ends: archive = end + keep, also when what follows fails or the daemon stops.
        self.keeping.keep(session)
        return job

    def _close(self, job: Job) -> None:
        """Archived on the Claude account, then read back so (else Conflict: not closed). Its archived entry is
        never let go once the archive was asked for: one still active waits under Archived until it is used
        (`SessionArchive.revive` lists it again), the safe direction."""
        assert self.remote is not None
        if not self.keeping.kept(job.remote_id):  # tried again after its entry went: read now, never the cache
            self._keep_unlisted(job)
        if not job.close_requested:
            job.close_requested = True  # before it is asked: from here on, its entry is never let go
            self._save(job)
        try:
            self.remote.close(job.remote_id)
            for attempt in range(READ_BACKS):
                if self.remote.closed(job.remote_id):
                    self.keeping.ensure(job.remote_id)
                    job.closed = True
                    self._save(job)
                    logger.info("continuing %s: archived on Remote Control", job.remote_id)
                    return
                if attempt + 1 < READ_BACKS:
                    self.sleep(1.0)
            raise Conflict("Remote Control still lists it as active")
        except FAILED:
            if self._ensure_kept(job, quiet=True):  # it landed after all (a late archive, a lost answer)
                return
            raise

    def _ensure_kept(self, job: Job, quiet: bool = False) -> bool:
        """Blocking: Remote Control read now (never the poll's cache). Archived there: its entry kept (from what the
        run kept, else read back from Remote Control) and the run closed; True. Still active: False, nothing
        changed. Unreadable: raised, or with `quiet` False."""
        assert self.remote is not None
        try:
            closed = self.remote.closed(job.remote_id)
        except FAILED:
            if quiet:
                return False
            raise
        if not closed:
            return False
        self.keeping.ensure(job.remote_id)
        if not self.keeping.kept(job.remote_id):
            self._keep_unlisted(job)
        if not job.closed:
            job.closed = True
            self._save(job)
        return True

    def _keep_unlisted(self, job: Job) -> None:
        """Its entry, read from Remote Control now: its view and conversation; name, machine, folder the run's."""
        assert self.remote is not None
        view, items = self.remote.read_unlisted(job.remote_id)
        view = view.model_copy(update={"name": job.name or view.name, "machine": job.machine or view.machine,
                                       "cwd": job.cwd or view.cwd})  # fmt: skip
        self.keeping.keep(view, items)

    def _let_go(self, job: Job) -> Place:
        """Its conversation as its machine sees it, once no process there has it open (or the wait is over), and
        whether its resume would start there now."""
        waited = 0.0
        while True:
            place = self.look(job.node, None, job.agent_id, job.cwd)
            if not place.live or waited >= LET_GO_SECONDS:
                return place
            self.sleep(1.0)
            waited += 1.0

    def _start(self, job: Job, actor: str) -> Continuation:
        job.step, job.reason, job.conflict = ContinueStep.STARTING, None, None
        self._save(job)
        try:
            place = self._let_go(job)
            job.login_notice = check_login(job.source_email, place.login_email, place.login_label, job.machine)
            if place.live and place.holder == DESKTOP:
                raise Conflict(
                    f"the Claude app on {job.machine} still has it open: close that conversation there, or quit "
                    "the app, then Retry"
                )
            if place.live:
                raise Conflict(
                    f"this conversation is still running in another Claude Code process on {job.machine}: quit it "
                    "there first, then Retry"
                )
            if not place.transcript:
                raise Conflict(f"its transcript is no longer on {job.machine}")
            if place.unready:
                raise Conflict(place.unready)
            if self.runtime is None or (runtime := self.directory.local.runtimes.get(self.runtime)) is None:
                raise Conflict("Continue in terminal is off here: no one runtime continues Remote Control")
            request = CreateSession(
                runtime=runtime.name, cwd=job.cwd, name=cleaned(job.name),  # a title from the Claude app
                args=[*runtime.config.resume, place.agent_id or job.agent_id], node=job.node,
            )  # fmt: skip
            started = self.launcher.create(request, continuation_source=job.source_email)
        except FAILED as exc:
            if isinstance(exc, Conflict) and exc.response.code is not None:
                job.conflict = exc.response
            return self._failed(
                job, actor, f"It is closed in the Claude app, but did not start on {job.machine}: {exc}"
            )
        try:
            self.carry(job, started)
        except Exception:  # it runs: what it carries over is no reason to start it again
            logger.exception("continuing %s: carrying its marks over to %s failed", job.remote_id, started.id)
        job.step, job.session_id = ContinueStep.DONE, started.id
        self._save(job)
        self.keeping.drop(job.remote_id)  # its pane has the whole conversation, and its old id leads there
        self.audit.record(actor, "continue-in-terminal", job.remote_id, f"session={started.id} machine={job.machine}")
        return _view(job)

    def _failed(self, job: Job, actor: str, why: str) -> Continuation:
        job.step, job.reason = ContinueStep.FAILED, why
        self._save(job)
        if self.remote is not None:
            try:
                self._ensure_kept(job)  # archived there after all: kept, whatever the run kept before
            except FAILED as exc:
                logger.warning("continuing %s: Remote Control not read (%s)", job.remote_id, exc)
        self.keeping.note(job.remote_id, why)
        stage = "start" if job.closed else "close"
        self.audit.record(actor, "continue-in-terminal-failed", job.remote_id, f"at={stage} machine={job.machine}")
        logger.warning("continuing %s failed at %s", job.remote_id, stage)
        return _view(job)

    def _save(self, job: Job) -> None:
        self.store.save(job)
        retryable = self._retryables()
        if job.step == ContinueStep.FAILED:
            retryable.add(job.remote_id)
        else:
            retryable.discard(job.remote_id)
        self.changed()

    def _retryables(self) -> set[str]:
        """The runs that failed, offered again (Retry) on their archived entry. `restore` keeps entries without
        going through `_save` for a run whose step it leaves as it is (failed): it is already in this set."""
        if self._retryable is None:
            self._retryable = {j.remote_id for j in self.store.all() if j.step == ContinueStep.FAILED}
        return self._retryable

    # --- one lost before its entry was kept ---------------------------------------------------

    def restore(self, remote_id: str | None, actor: str) -> list[str]:
        """Blocking (Remote Control is read). On the owner's request, never on its own: a session an earlier
        Continue in terminal closed on the Claude account but did not start, and kept nothing of (before
        `keeping.py`), kept under Archived again: its view and conversation read back from Remote Control (an
        archived session's log stays there), its name, machine and folder from the run's own record; its marks,
        names and team are kept by its id already. Its Retry is offered there. `remote_id` None: each such one.
        The ids kept."""
        if self.remote is None or self.keeping.archive is None:
            raise Conflict("Remote Control is not set up here")
        jobs = self.store.all() if remote_id is None else [j for j in [self.store.get(remote_id)] if j]
        if remote_id is not None and not jobs:
            raise NotFound(f"no Continue in terminal was run for {remote_id}")
        restored: list[str] = []
        for job in jobs:
            if job.step != ContinueStep.FAILED or self.keeping.kept(job.remote_id):
                continue
            if not self._ensure_kept(job):  # read now: active there again (used in the Claude app), left as it is
                continue
            self.keeping.note(job.remote_id, f"{job.reason or ''} (Restored under Archived.)".strip())
            self.audit.record(actor, "continue-in-terminal-restored", job.remote_id, f"machine={job.machine}")
            restored.append(job.remote_id)
        if restored:
            self.changed()
        return restored

    # --- after a stop -------------------------------------------------------------------------

    def recover(self) -> None:
        """Blocking (Remote Control is read). At start: each run the daemon stopped in the middle of is settled,
        untouched (still active on Remote Control: its entry let go) or archived and kept, with a Retry."""
        for job in self.store.all():
            with self._guard:
                if job.remote_id in self._runs:
                    continue
                self._runs.add(job.remote_id)  # a POST meanwhile says how far it got, and runs nothing
            try:
                self._recover(job)
            except FAILED as exc:
                logger.warning("continuing %s: not settled after a stop (%s): at the next start", job.remote_id, exc)
            finally:
                with self._guard:
                    self._runs.discard(job.remote_id)

    def _recover(self, job: Job) -> None:
        if job.step == ContinueStep.DONE:
            self.keeping.drop(job.remote_id)  # stopped before its entry was let go
            return
        if job.step not in (ContinueStep.CLOSING, ContinueStep.STARTING):
            return
        # Read now. Never asked to archive and still active there: untouched, its entry let go. Archived there:
        # kept (whatever went meanwhile). Asked, and still active: its entry stays (the archive may land) until it
        # is used, or a Try again archives it. Unreadable: the next start.
        if not job.closed and not job.close_requested and self.remote is not None:
            if not self.remote.closed(job.remote_id):
                self.keeping.drop(job.remote_id)
                job.step, job.reason = ContinueStep.FAILED, "muxtower stopped before it was closed: nothing changed."
                self._save(job)
                return
        self._ensure_kept(job)
        why = f"muxtower stopped while it was being continued on {job.machine}."
        logger.warning("continuing %s: %s", job.remote_id, why)
        job.step, job.reason = ContinueStep.FAILED, why
        self._save(job)
        self.keeping.note(job.remote_id, why)


def _app_open(place: Place, machine: str) -> str | None:
    """Refused with, before it is archived, while the Claude app has it open (the app's own process holds it)."""
    if not (place.live and place.holder == DESKTOP):
        return None
    return f"The Claude app on {machine} has this conversation open: close it there first."


def _app_open_notice(place: Place, machine: str) -> str | None:
    """`Continuation.app_open`: the same, with what an app that can ask to wait offers (`wait_for_app`)."""
    said = _app_open(place, machine)
    return (
        f"{said} Or archive it now and muxtower waits up to {int(LET_GO_SECONDS)} s for the app to let go."
        if said
        else None
    )


def _place_reason(place: Place, machine: str) -> str | None:
    """Why its conversation, as its machine sees it, cannot be continued (before anything is archived)."""
    if place.agent_id is None:
        return f"Its conversation was not found on {machine}: no Claude Code there names it"
    if not place.transcript:
        return f"Its transcript is not on {machine}"
    if place.live and place.holder != DESKTOP:  # a terminal's Claude Code, which no archive ends
        how = f" ({place.holder})" if place.holder else ""
        return (
            f"This conversation is still running in another Claude Code process on {machine}{how}: quit it there first"
        )
    if not place.checked:  # never archived on hope
        return f"{machine} cannot check that it would start there before it is archived: update muxtower there first"
    if place.unready:
        return f"It would not start on {machine}: {place.unready}"
    return None


def _view(job: Job) -> Continuation:
    return Continuation(
        step=job.step, reason=job.reason, machine=job.machine, session_id=job.session_id,
        retry=job.step == ContinueStep.FAILED and job.closed, login_notice=job.login_notice, conflict=job.conflict,
    )  # fmt: skip
