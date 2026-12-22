"""Work one session hands another (`send_task`): sent as a message that says who it is from, and recorded.

The receiver is named by its session id, or by a role of the sender's project (when only one session has
it). team_tasks is the queue: `send` checks the task, stores it held and wakes the delivery loop, which
alone sends (one writer, like every loop here). It goes through each receiver's held tasks in order: one
on Remote Control gets them at once (structured messages, queued by Claude Code); one in tmux too, typed
in, unless it waits on the owner (a permission prompt or a question), where typing would answer the
prompt: its tasks then wait until it stops waiting, the later behind the earlier. One whose last turn failed gets
one task once that is due (`releases.py`), typed only into an input box that is empty for certain. Nor is one typed
after text already in its input box (a draft), which it would join: it waits until the box is empty, a message of
muxtower's own left there sent first (`TerminalService._box_empty`); nor
while it starts fresh (`Session.fresh_start`): it waits for the handover to be sent; nor, for a while, to a session
just started again (`after_start`: an archived one resumed with a prompt) until it is first idle at its prompt, so
nothing is typed into an agent still loading (READY_SECONDS at most, then as any other).
A task that cannot be delivered (its receiver archived, or gone for MISSING_SECONDS: a session a source has not
listed again yet after a restart, or a node's not reported yet, is waited for) is never dropped unsaid: its sender,
when a session still there, gets a task back saying so (`bounce`, headed as muxtower's event); else the owner is
told (`undelivered`: a push, set by the app). One told so as its Enter was not taken, then sent after all, is set
delivered and whoever was told is told that too (`proved`).
Why a task waits is kept on it (`held_reason`, cleared when a send fails for another reason) and said wherever it
shows (`held_note` for agents; the app words it itself). A send that fails stays held for the next round, and a
restart goes on where it stopped. Nothing here schedules work; the record is for seeing what was asked of whom."""

import asyncio
import logging
import threading
import time
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import UTC, datetime
from functools import partial
from typing import Any

from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.errors import Conflict, Invalid, NotFound, box_taken, input_disabled
from muxtower.infra.bus import EventBus
from muxtower.runtimes.errors import OWNERS, SAID, ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.failures import prompt_digest
from muxtower.sessions.models import Session
from muxtower.sessions.ports import SessionSource
from muxtower.teams.heads import (
    EVENT,
    TASK,
    device_label,
    head_label,
    names_sender,
    session_label,
    strip_brought,
)  # fmt: skip
from muxtower.teams.ports import HeldReason, Task, TaskRepository
from muxtower.teams.releases import Releases
from muxtower.teams.service import Member, TeamService
from muxtower.terminal.models import SendInput

logger = logging.getLogger("muxtower.teams")

PREFIX = TASK
TEXT_CHARS = 20000
CONCIERGE = "concierge"  # the `to` that reaches the concierge, whatever it is named
RETRY_SECONDS = 30.0  # held tasks are tried again this often, besides on a new task and every change of state
MISSING_SECONDS = 120.0  # a receiver not found is waited for this long before its task is undeliverable
EXCERPT_CHARS = 200  # how much of a task not delivered is quoted back
BOUNCE_LABEL = "muxtower event"  # who a task back about one not delivered is from (`bounce`)
READY_SECONDS = 120.0  # how long a session just started again is waited for to be idle (`after_start`)


def label(sender: Member | None, device: str) -> str:
    if sender is None:
        return device_label(device)
    return session_label(sender.session.name, sender.role, sender.session.id)


def box_note(name: str, receiver: Session | None) -> str:
    """A task held as its receiver's input box holds text; the cause said when it is a message not sent."""
    if receiver is not None and receiver.unsent is not None:
        return (
            f"{name}'s input box holds a message typed but not sent (its Enter was not taken): it gets the task "
            "once that is sent or the box is cleared"
        )
    return f"{name}'s input box holds text (a draft or a message not sent): it gets the task once the box is empty"


def disabled_note(name: str) -> str:
    return (
        f"{name}'s input box takes no messages now (its terminal shows a sub-agent, or something to answer or wait "
        "for): it gets the task once the box takes them again"
    )


def held_note(task: Task, receiver: Session | None) -> str | None:
    """Why a held task waits, said for whoever reads the task list (`send_task`, `my_team`, the app)."""
    if task.status != "held" or task.held_reason is None:
        return None
    name = receiver.name if receiver else task.to_id
    if task.held_reason == HeldReason.INPUT_BOX:
        return box_note(name, receiver)
    if task.held_reason == HeldReason.INPUT_DISABLED:
        return disabled_note(name)
    if task.held_reason == HeldReason.PROMPT:
        return f"{name} is waiting on the owner (a prompt): it gets the task as soon as that is answered"
    if task.held_reason == HeldReason.ERROR:
        error = receiver.pending.error if receiver and receiver.pending else None
        if error is None or error.kind not in OWNERS:
            why = f" ({SAID[error.kind]})" if error else ""
            return f"{name}'s last turn failed{why}: it gets the task once that has passed"
        do = "sign in there" if error.kind == ErrorKind.LOGIN_REQUIRED else "change that"
        return f"{name}'s last turn failed: {SAID[error.kind]}. The owner has to {do}, or press Try again in the app"
    if task.held_reason == HeldReason.FRESH_START:
        return f"{name} is starting a fresh conversation: it gets the task after it is told its role again"
    return None


def _by_remote_control(session: Session) -> bool:
    """Its messages go structured (Remote Control with no pane, a Codex shared thread): they cannot land in a
    prompt. A Claude Code pane also on Remote Control is typed into, like any pane."""
    return session.source is SessionSource.REMOTE_CONTROL or (
        session.remote_id is not None and session.capabilities.linked_thread
    )


def excerpt(text: str) -> str:
    said = " ".join(text.split())
    return said if len(said) <= EXCERPT_CHARS else said[: EXCERPT_CHARS - 1] + "…"


def undelivered_text(task: Task, why: str) -> tuple[str, str]:
    """The owner's push about a task not delivered (`TaskService.undelivered`): its title and body."""
    return f"Task not delivered to {task.to_id}", f"{why}. From {task.from_label}: {excerpt(task.text)}"


def corrected_text(task: Task) -> tuple[str, str]:
    """The owner's push once a task said not delivered went (`TaskService.corrected`)."""
    return f"Task delivered to {task.to_id} after all", f"From {task.from_label}: {excerpt(task.text)}"


def stuck_text(session_id: str) -> tuple[str, str]:
    """The owner's push about a message in an input box that no Enter sends (`SubmitChecks.stuck`)."""
    said = "A message muxtower typed may still be in it, not sent: send or clear it in its terminal. Its tasks wait."
    return f"{session_id}'s input box is stuck", said


def from_owner(task: Task) -> bool:
    """Sent by a device (the owner's app or glasses), not by a session, a trigger, the Inbox, muxtower, or the
    `muxtower` command's token (`mcp/caller.py` `cli`: an agent can read it). A device's name is its own, so
    the command's label is no other device's (`TokenService.create` refuses a name taken)."""
    return task.from_id is None and names_sender(task.from_label) and task.from_label != device_label(CLI_TOKEN_NAME)


def typed(task: Task) -> str:
    """The task as it is typed into its receiver. A text that opens with the label a caller gave (a trigger's
    "[trigger <name>] external event data …") says who it is from already: not said twice. Never a session's or a
    device's label: their tasks always go headed, or one could leave its head off by opening with its own label."""
    given = task.from_id is None and not names_sender(task.from_label)
    said = given and task.text.startswith(f"[{head_label(task.from_label)}]")  # as its head would say it
    return task.text if said else f"{PREFIX} {head_label(task.from_label)}] {task.text}"


class TaskService:
    def __init__(self, teams: TeamService, directory: SessionDirectory, repo: TaskRepository) -> None:
        self.teams = teams
        self.directory = directory
        self.repo = repo
        self.answer_seconds: float | None = None  # set by a test; else `answer_wait`
        self.releases = Releases(repo)  # of tasks to a session whose last turn failed
        self.others: list[Callable[[str], bool]] = []  # whether something else waits to be told to it (watch events)
        self._proved: list[str] = []  # messages sent after all, by id: settled by the loop
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._answers: dict[int, Future[str]] = {}  # what became of a task its sender waits on
        self._lock = threading.Lock()
        self._loading: dict[str, float] = {}  # a session just started again → until when it is waited for
        self._missing: dict[int, float] = {}  # a task whose receiver is not found → since when (in memory)
        # The owner told of a task not delivered whose sender cannot be (a device, a trigger, the Inbox, a session
        # gone): (the task, why). Set by the app (a push); unset: logged only.
        self.undelivered: Callable[[Task, str], None] = lambda task, why: None
        self.clock: Callable[[], float] = time.monotonic
        # The owner told that a task said not delivered went after all (set by the app: a push).
        self.corrected: Callable[[Task], None] = lambda task: None
        self.changed: Callable[[], None] = lambda: None  # a task added, or what became of one: set by the app

    def answer_wait(self) -> float:
        """How long `send` waits for the loop to say what became of its task: past the longest wait for a typed
        message's verdict, so one that goes is said delivered, not queued. A loop busy with others can take longer."""
        return self.directory.longest_verdict() if self.answer_seconds is None else self.answer_seconds

    def proved(self, typed_id: str) -> None:
        """From any thread, never blocking: a message told as not sent went after all. The loop sets its task right."""
        with self._lock:
            self._proved.append(typed_id)
        self.wake()

    def _set_right(self) -> None:
        with self._lock:
            proved, self._proved = self._proved, []
        for typed_id in proved:
            task = self.repo.undelivered_as(typed_id)
            if task is None:
                continue  # the owner's, an agent's message: no task
            task.status, task.delivered_at, task.typed_id = "delivered", datetime.now(UTC), None
            self.repo.update(task)
            logger.info("task %s to %s delivered after all", task.id, task.to_id)
            told = f"Your task {task.id} to {task.to_id}, said not delivered, was sent after all: do not send it again."
            self._say(task, told, partial(self.corrected, task))
            self.changed()

    def _say(self, task: Task, told: str, owner: Callable[[], None]) -> None:
        """About a task: `told` to its sender, a session still there (a task back), else the owner is."""
        sender = self.directory.find(task.from_id) if task.from_id else None
        try:
            if sender is not None and not sender.archived_at and sender.id != task.to_id:
                self.bounce(sender.id, told)
            else:
                owner()
        except Exception:  # noqa: BLE001 - the loop must go on; the task's status says it
            logger.exception("could not tell anyone what became of task %s", task.id)

    def after_start(self, session_id: str, seconds: float = READY_SECONDS) -> None:
        """Its agent was just started (again): its tasks wait until it is first idle, `seconds` at most. Kept in
        memory only: after a restart its tasks go as any other's."""
        with self._lock:
            self._loading[session_id] = self.clock() + seconds

    def _still_loading(self, session: Session) -> bool:
        with self._lock:
            until = self._loading.get(session.id)
            if until is None:
                return False
            if session.state == AgentState.IDLE or self.clock() >= until:
                del self._loading[session.id]
                return False
            return True

    def receiver(self, to: str, sender: Member | None) -> Member:
        """Blocking. A session id; else `role@project` (split at the last @, both without regard to case); else
        a role among the sender's project (every project's, for a device). A role with an @ in it, whose last
        part names no project, is still found in the sender's own. `concierge`: the concierge, as its service
        records its session (on a node: the hub's, which answers its sessions' tasks), never a session by name
        or role."""
        if " ".join(to.split()).lower() == CONCIERGE:
            concierge = self.directory.find(self.directory.concierge_id) if self.directory.concierge_id else None
            if concierge is None:
                raise NotFound("no concierge is running")
            return self.teams.member(concierge)
        if session := self.directory.find(to):
            return self.teams.member(session)
        everyone = self.teams.members()
        role, at, named = to.rpartition("@")
        projects = {m.project.lower(): m.project for m in everyone}
        project = projects.get(" ".join(named.split()).lower()) if at else None
        if at and project is None and not any(" ".join(to.split()).lower() == (m.role or "").lower() for m in everyone):
            raise NotFound(
                f"no project {named.strip()!r}: projects are {', '.join(sorted(projects.values())) or 'none yet'}"
            )
        if project is None:
            role = to
        wanted = " ".join(role.split()).lower()
        members = [m for m in everyone if (project is not None and m.project == project) or (
            project is None and (sender is None or m.project == sender.project))]  # fmt: skip
        members = [m for m in members if sender is None or m.session.id != sender.session.id]
        found = [m for m in members if (m.role or "").lower() == wanted]
        if len(found) == 1:
            return found[0]
        where = f"project {project}" if project else (f"project {sender.project}" if sender else "any project")
        if found:
            options = "; ".join(f"{m.session.id} ({m.session.name}, {m.session.state.value})" for m in found)
            raise Conflict(f"{len(found)} sessions have role {role.strip()!r} in {where}: send to one of {options}")
        roles = sorted({m.role for m in members if m.role})
        known = f"roles there: {', '.join(roles)}" if roles else "nobody there has a role yet"
        raise NotFound(f"no session {to!r} and no role {role.strip()!r} in {where} ({known})")

    def send(
        self, sender_id: str | None, device: str, to: str, text: str, from_label: str | None = None, wait: bool = True
    ) -> tuple[Task, Member, str]:
        """Blocking. Queues the task for the delivery loop and waits a moment for what became of it:
        delivered, waiting (the receiver waits on the owner), undeliverable, or queued (not yet known).
        `from_label`: who it is from, said as given (a trigger), instead of the sender's or device's. `wait`
        false: queued, without waiting (a caller that may be on the event loop the delivery loop runs on)."""
        # A head the text brings is not believed: the real one goes first (a trigger's own, which it opens with, kept).
        given = from_label if from_label and not names_sender(from_label) else None
        body = strip_brought(text.strip(), given).strip()
        if not body:
            raise Invalid("a task needs some text")
        if len(body) > TEXT_CHARS:
            raise Invalid(f"a task is at most {TEXT_CHARS} characters")
        sender = self.teams.find(sender_id) if sender_id else None
        receiver = self.receiver(to, sender)
        if sender and receiver.session.id == sender.session.id:
            raise Invalid("that is you")
        frm = from_label or label(sender, device)
        task = Task(0, datetime.now(UTC), sender_id, frm, receiver.session.id, body, "held")
        if not from_owner(task):  # refused at once, told to the caller (`sessions/shell_prefix.py`)
            self.directory.refuse_unowned_text(receiver.session, typed(task))
        answer: Future[str] = Future()
        with self._lock:
            self.repo.add(task)
            self._answers[task.id] = answer
        self.changed()
        try:
            if not self.wake() or not wait:
                return task, receiver, "queued"  # no loop runs (yet): it sends once one does
            return task, receiver, answer.result(self.answer_wait())
        except FutureTimeout:
            return task, receiver, "queued"
        finally:
            with self._lock:
                self._answers.pop(task.id, None)

    def wake(self) -> bool:
        """From any thread: the delivery loop goes through the queue now. False while none runs."""
        if self._loop is None or self._wake is None:
            return False
        self._loop.call_soon_threadsafe(self._wake.set)
        return True

    def deliver(self) -> None:
        """Blocking; the delivery loop's only, which alone sends. Each receiver's held tasks in order: one
        that cannot go now (its receiver waits on the owner, or the send failed) keeps the later ones back."""
        self._set_right()
        self.releases.look(self.directory.find)
        self._tell_failed()
        queues: dict[str, list[Task]] = defaultdict(list)
        for task in self.repo.held():
            queues[task.to_id].append(task)
        for to_id, queue in queues.items():
            session = self.directory.find(to_id)
            for task in queue:
                outcome = self._send(task, session)
                self._answer(task.id, outcome)
                if outcome in ("waiting", "box_taken", "input_disabled", "failed"):
                    break  # the rest of this receiver's queue waits behind it

    def _send(self, task: Task, session: Session | None) -> str:
        """Blocking. delivered, undeliverable, waiting (on the owner), box_taken (its input box holds text),
        input_disabled (it takes no message now) or failed: the last four, it stays held."""
        if session is None:
            since = self._missing.setdefault(task.id, self.clock())
            if self.clock() - since < MISSING_SECONDS:  # not listed (yet, again): its source may be catching up
                self._held(task, None)
                return "failed"
            return self._undeliverable(task, f"{task.to_id} is gone")
        self._missing.pop(task.id, None)
        if session.archived_at:
            return self._undeliverable(task, f"{session.name} ({session.id}) is archived")
        message = typed(task)
        if not from_owner(task):  # checked again as it goes in: a task held from before the check, a bounce
            try:
                self.directory.refuse_unowned_text(session, message)
            except Conflict as exc:
                return self._undeliverable(task, str(exc).rstrip("."))
        if session.fresh_start is not None:  # nothing comes between its clear and its handover
            self._held(task, HeldReason.FRESH_START)
            return "waiting"
        if self._still_loading(session):  # typed now, it could land in an agent not yet drawn
            self._held(task, None)
            return "waiting"
        failed = session.state == AgentState.ERROR
        mark = self.directory.typed_mark()
        body = SendInput(text=message, enter=True, after_error=failed)

        def send() -> bool:
            if _by_remote_control(session):
                self.directory.send_input(session.id, body)
                return True
            return self.directory.send_if_no_dialog(session.id, body)

        try:
            if not (self.releases.through(session, send) if failed else send()):
                self._held(task, HeldReason.ERROR if failed else HeldReason.PROMPT)
                return "waiting"
        except Exception as exc:  # noqa: BLE001 - held, and tried again: the loop must go on
            if box_taken(exc):
                self._held(task, HeldReason.INPUT_BOX)
                return "box_taken"
            if input_disabled(exc):
                self._held(task, HeldReason.INPUT_DISABLED)
                return "input_disabled"
            logger.warning("task %s to %s not delivered yet: %s", task.id, session.id, exc)
            self._held(task, None)  # the box (or a prompt) was not what held it this time: nothing known now
            return "failed"
        if not _by_remote_control(session) and self.directory.sent_after(session.id, mark) is False:
            # Not typed again: once it is sent from the box, a second copy would go too.
            task.typed_id = self.directory.typed_id(session.id)
            return self._undeliverable(
                task,
                f"it was typed into {session.name}'s input box, but its Enter was not taken: it waits there unsent",
                " Do not send it again: muxtower presses Enter on it again before the next message, the owner can "
                "send it too, and you are told if it goes.",
            )
        task.status, task.delivered_at, task.held_reason = "delivered", datetime.now(UTC), None
        task.prompt = prompt_digest(message)
        error = session.pending.error if failed and session.pending else None
        task.failed_before = error.since if error else None
        self.repo.update(task)
        self.changed()
        return "delivered"

    def _tell_failed(self) -> None:
        """A task's sender, once, when the turn it started failed: known by its very prompt, so never claimed of
        another's, nor where its machine cannot say whose turn it was. It is not sent again."""
        if not (last := self.repo.last_delivered()):
            return
        sessions = {s.id: s for s in self.directory.list()}
        for task in last:
            session = sessions.get(task.to_id)
            error = session.pending.error if session and session.pending else None
            if session is None or session.state != AgentState.ERROR or error is None or error.prompt != task.prompt:
                continue
            if error.since == task.failed_before:
                continue  # the failure it was sent after: the same words, sent before. By one clock, its machine's
            task.failed = error.kind.value
            self.repo.update(task)
            told = f"Your task {task.id} reached {session.name}, but its turn failed: {SAID[error.kind]}."
            said = session.pending.detail if session.pending else None
            then = " It is not sent again by itself: send it again once that has passed."
            self._say(task, told + (f" It said: {excerpt(said)}" if said else "") + then, lambda: None)

    def retry(self, session_id: str) -> bool:
        """Blocking. The owner's Try again on a session whose last turn failed: the first of what is held for it goes
        now, one however often it is asked. False when nothing is held."""
        session = self.directory.get(session_id)
        if session.state != AgentState.ERROR:
            raise Conflict("its last turn did not fail")
        if not any(t.to_id == session.id for t in self.repo.held()) and not any(w(session.id) for w in self.others):
            return False
        if not self.releases.ask(session):
            raise Conflict("its machine's muxtower is too old to try again from here: update it")
        self.wake()
        self.changed()  # the others that send look again
        return True

    def _undeliverable(self, task: Task, why: str, then: str = "") -> str:
        """Marked so, and said: to its sender, a session still there (a task back), else to the owner. `then`:
        what the sender should do about it, said after the task's words."""
        self._missing.pop(task.id, None)
        said = excerpt(task.text)
        task.status = "undeliverable"
        self.repo.update(task)
        logger.warning("task %s to %s undeliverable: %s", task.id, task.to_id, why)
        told = f"Your task {task.id} to {task.to_id} was not delivered: {why}. It said: {said}{then}"
        self._say(task, told, lambda: self.undelivered(task, why))
        self.changed()
        return "undeliverable"

    def bounce(self, to_id: str, text: str) -> None:
        """A task back from muxtower (`BOUNCE_LABEL`, headed as its event): delivered like any, in order."""
        head = f"{EVENT}]"  # "[muxtower event]": read as muxtower's, never as the owner's words
        self.repo.add(Task(0, datetime.now(UTC), None, BOUNCE_LABEL, to_id, f"{head} {text}", "held"))
        self.wake()

    def _held(self, task: Task, reason: HeldReason | None) -> None:
        """Kept on the task, and said once (not at every round) while the reason stays. None: no reason known."""
        if task.held_reason == reason:
            return
        if reason is not None:
            logger.info("task %s to %s held: %s", task.id, task.to_id, reason.value)
        task.held_reason = reason
        self.repo.update(task)
        self.changed()

    def note(self, task: Task) -> str | None:
        """Blocking. Why it waits, when it is held (`held_note`)."""
        return held_note(task, self.directory.find(task.to_id)) if task.status == "held" else None

    def _answer(self, task_id: int, outcome: str) -> None:
        with self._lock:
            answer = self._answers.get(task_id)
        if answer is not None and not answer.done():
            answer.set_result(outcome)

    def recent(self, session_ids: list[str], each: int = 3) -> dict[str, list[Task]]:
        return self.repo.latest_to(session_ids, each)

    async def run_loop(self, bus: EventBus) -> None:
        self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("sessions", queue)
        bus.subscribe("attention:*", queue)

        async def changes() -> None:  # a receiver may have stopped waiting: a signal, nothing more
            while True:
                await queue.get()
                assert self._wake is not None
                self._wake.set()

        watcher = asyncio.create_task(changes())
        try:
            while True:
                try:
                    await asyncio.to_thread(self.deliver)  # first: what a restart left held
                except Exception:
                    logger.exception("could not deliver held tasks")
                try:
                    await asyncio.wait_for(self._wake.wait(), RETRY_SECONDS)
                except TimeoutError:
                    pass
                self._wake.clear()
        finally:
            watcher.cancel()
