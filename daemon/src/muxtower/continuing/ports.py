from dataclasses import dataclass
from typing import Any, Protocol

from muxtower.continuing.models import ContinueStep
from muxtower.errors import ConflictResponse


@dataclass(frozen=True)
class Place:
    """A conversation as the machine it ran on sees it (`place.look`)."""

    agent_id: str | None  # Claude Code's id for it, which `claude --resume` takes
    cwd: str | None  # the folder its Claude Code ran in: resumed there
    transcript: bool  # its transcript is on that machine
    live: bool  # a Claude Code process there still has it open
    holder: str | None = None  # how that process was started (`entrypoint`: claude-desktop, cli…)
    login_email: str | None = None
    login_label: str | None = None
    # Whether that machine checked that the resume would start there (its folder, the binary, tmux, its login, the
    # transcript in the login folder the launch uses): a node too old to check says nothing (False).
    checked: bool = False
    unready: str | None = None  # checked, and why it would not start

    def as_json(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id, "cwd": self.cwd, "transcript": self.transcript, "live": self.live,
            "holder": self.holder, "login_email": self.login_email, "login_label": self.login_label,
            "checked": self.checked, "unready": self.unready,
        }  # fmt: skip

    @staticmethod
    def of(raw: Any) -> "Place":
        raw = raw if isinstance(raw, dict) else {}
        agent, cwd, holder = raw.get("agent_id"), raw.get("cwd"), raw.get("holder")
        email, label, unready = raw.get("login_email"), raw.get("login_label"), raw.get("unready")
        return Place(
            agent if isinstance(agent, str) else None, cwd if isinstance(cwd, str) else None,
            raw.get("transcript") is True, raw.get("live") is True, holder if isinstance(holder, str) else None,
            email if isinstance(email, str) else None, label if isinstance(label, str) else None,
            raw.get("checked") is True, unready if isinstance(unready, str) else None,
        )  # fmt: skip


@dataclass
class Job:
    """One Remote Control session being continued, kept (`repository.py`)."""

    remote_id: str
    machine: str
    node: str | None
    cwd: str
    agent_id: str
    name: str
    unread: bool
    step: ContinueStep
    closed: bool = False
    reason: str | None = None
    session_id: str | None = None
    source_email: str | None = None
    login_notice: str | None = None
    conflict: ConflictResponse | None = None
    # Saved before Remote Control is asked to archive it: once set, its entry is never let go (the archive may land
    # whatever was answered); unset, a run the daemon stopped in found it untouched.
    close_requested: bool = False


class JobStore(Protocol):
    def get(self, remote_id: str) -> Job | None: ...
    def save(self, job: Job) -> None: ...
    def all(self) -> list[Job]: ...
