"""Team trust: muxtower answers a session's workspace-trust dialog for the owner when the folder is the team's own
(`decide.py`), on the daemon that runs the session (only it reads the screen and the folder, and types). The team
folders come from the hub (`marks.py`): asked over the link by a node. Started by the session's attention event,
as auto-approve is; the answer is the phone's Trust, given only on a fresh capture of the workspace dialog naming
that folder (`ApprovalService.approve`, `team_folder`).

What it trusted goes in this daemon's audit log, and the hub tells the owner (a `team_trust` notice). When it
leaves the dialog to the owner, the prompt says why (`PendingAction.note`). A hub that cannot say (an old one,
no link), or anything unexpected: nothing is typed, and the owner answers."""

import asyncio
import logging
import os
from collections.abc import Callable
from typing import Any

from muxtower.approval.service import ApprovalService
from muxtower.errors import Conflict
from muxtower.infra.audit import AuditLog
from muxtower.infra.bus import EventBus
from muxtower.runtimes.models import AgentState
from muxtower.sessions.service import SessionService
from muxtower.teamtrust.conversed import has_team_trust
from muxtower.teamtrust.decide import Decision, decide

logger = logging.getLogger("muxtower.team_trust")
RETRY_SECONDS = 0.5
RETRY_FOR_SECONDS = 6.0

# The team folders of a session (`TeamMarks.answer`): {project, enabled, folders}; asked of the hub.
AskFolders = Callable[[str], dict[str, Any] | None]
# Tells the owner it trusted a folder: (session id, folder, project).
Told = Callable[[str, str, str], None]


class TeamTrust:
    def __init__(
        self, approvals: ApprovalService, audit: AuditLog, ask_folders: AskFolders, told: Told,
        publish: Callable[[str], None] = lambda topic: None, home: str | None = None,
    ) -> None:  # fmt: skip
        self.approvals = approvals
        self.audit = audit
        self.ask_folders = ask_folders
        self.told = told
        self.publish = publish
        self.home = home or os.path.expanduser("~")
        self._busy: set[str] = set()
        self._tasks: set[asyncio.Task[None]] = set()  # kept while they run

    @property
    def sessions(self) -> SessionService:
        return self.approvals.sessions

    def _on_dialog(self, session_id: str) -> bool:
        """Its own session (this daemon's), showing a workspace dialog muxtower may answer."""
        record = self.sessions.repo.get(session_id)
        if record is None:
            return False
        runtime = self.sessions.runtime_of(record)
        if runtime is None or not has_team_trust(runtime):
            return False
        effective = self.sessions.effective(record)
        if effective.state != AgentState.NEEDS_TRUST:
            return False
        return any(r.team_trust and r.name == effective.matched_rule for r in runtime.config.rules)

    def _note(self, session_id: str, why: str | None) -> None:
        self.sessions.live_of(session_id).trust_note = why
        self.publish("sessions")

    def decide(self, session_id: str) -> tuple[Decision | None, str]:
        """Blocking. The decision, and the project; None and why when there is nothing to decide on."""
        record = self.sessions.record(session_id)
        runtime = self.sessions.runtime_of(record)
        try:
            answer = self.ask_folders(session_id)
        except Exception as exc:  # noqa: BLE001 - offline, slow, too old: the owner answers
            logger.info("team trust: no team folders for %s: %s", session_id, exc)
            return None, ""
        if not answer:
            return None, ""
        project = str(answer.get("project") or "")
        if not answer.get("enabled", False):
            return None, project
        folders = [f for f in answer.get("folders") or [] if isinstance(f, str)]
        trust = runtime.config.trust if runtime else None
        if runtime is None or trust is None:
            return None, project
        screen = self.sessions.live_of(session_id).screen
        rule = screen.classification.rule if screen else None
        wide = screen is None or rule is None or runtime.trusts_repository(rule, screen.text)
        decision = decide(record.cwd, self.approvals.pane_folder(record), folders, trust, self.home, wide)
        return decision, project

    async def _try(self, session_id: str) -> None:
        if not await asyncio.to_thread(self._on_dialog, session_id):
            return
        decision, project = await asyncio.to_thread(self.decide, session_id)
        if decision is None:
            why = f"team trust is off for {project}" if project else None
            await asyncio.to_thread(self._note, session_id, why)
            return
        if not decision.trusted:
            logger.info("team trust declined for %s: %s", session_id, decision.why)
            await asyncio.to_thread(self._note, session_id, f"Not trusted for you: {decision.why}")
            return
        for _ in range(int(RETRY_FOR_SECONDS / RETRY_SECONDS)):
            try:
                await asyncio.to_thread(
                    self.approvals.approve, session_id, None, True, None, decision.folder, decision.wide
                )
            except Conflict:
                await asyncio.sleep(RETRY_SECONDS)  # not drawn yet
                continue
            except Exception as exc:  # noqa: BLE001 - another dialog, another folder: the owner answers
                logger.info("team trust did not answer for %s: %s", session_id, exc)
                await asyncio.to_thread(self._note, session_id, f"Not trusted for you: {exc}")
                return
            self.audit.record(
                "team-trust", "trust", session_id,
                f"project={project} folder={decision.folder} repo={decision.repository} matched={decision.matched} "
                f"compared={decision.compared}",
            )  # fmt: skip
            await asyncio.to_thread(self._note, session_id, None)
            try:
                await asyncio.to_thread(self.told, session_id, decision.folder, project)
            except Exception:  # noqa: BLE001 - the notice is news; the audit row is the record
                logger.info("team trust could not tell the hub about %s", session_id, exc_info=True)
            return
        logger.info("team trust gave up on %s: the dialog was not ready", session_id)
        await asyncio.to_thread(
            self._note, session_id, "Not trusted for you: the dialog was not ready; answer it yourself"
        )

    async def run_loop(self, bus: EventBus) -> None:
        queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        bus.subscribe("attention:*", queue)
        while True:
            topic, _ = await queue.get()
            session_id = topic.split(":", 1)[1]
            if session_id in self._busy:
                continue
            self._busy.add(session_id)
            self._tasks.add(asyncio.create_task(self._guarded(session_id)))

    async def _guarded(self, session_id: str) -> None:
        try:
            await self._try(session_id)
        except Exception:
            logger.exception("team trust failed for %s", session_id)
        finally:
            self._busy.discard(session_id)
            self._tasks = {t for t in self._tasks if not t.done()}
