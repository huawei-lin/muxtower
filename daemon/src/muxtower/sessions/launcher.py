"""Starting a session: in a tmux session of muxtower's own, or without a terminal in a source that runs
its runtime so (`HeadlessStarter`: Codex in muxtower's own app-server)."""

import shutil
from typing import Protocol

from muxtower.errors import Conflict, ConflictCode, Invalid
from muxtower.runtimes.models import ModeInfo, RuntimeInfo
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.folders import complete_folders
from muxtower.sessions.launch import prepare_cwd
from muxtower.sessions.models import CreateSession, Session
from muxtower.sessions.ports import HeadlessStarter
from muxtower.terminal.models import SendInput


class NodeStarter(Protocol):
    def create(self, name: str, request: CreateSession, *, continuation_source: str | None = None) -> Session: ...
    def list_folders(self, name: str, prefix: str) -> list[str]: ...


class Launcher:
    def __init__(
        self, directory: SessionDirectory, starters: list[HeadlessStarter], nodes: NodeStarter | None = None
    ) -> None:
        self.directory = directory
        self.starters = {s.runtime: s for s in starters}
        self.nodes = nodes  # a node of this daemon starts it, when asked to (`CreateSession.node`)

    def headless_runtimes(self) -> set[str]:
        return set(self.starters)

    def runtimes(self) -> list[RuntimeInfo]:
        return [
            RuntimeInfo(
                name=rt.name,
                label=rt.config.display_label,
                icon=rt.icon.id if rt.icon else None,
                binary=rt.config.binary,
                available=shutil.which(rt.config.binary) is not None,
                has_hooks=rt.config.hooks is not None,
                headless=rt.name in self.starters,
                permission_modes=[
                    ModeInfo(id=m.id, label=m.label, dangerous=m.dangerous) for m in rt.config.permission_modes
                ],
                default_mode=self.directory.local.launch_defaults(rt.name)[0],
            )  # fmt: skip
            for rt in self.directory.local.runtimes.values()
        ]

    def list_folders(self, prefix: str = "", node: str | None = None) -> list[str]:
        if node is not None:
            if self.nodes is None:
                raise Conflict("no node has joined this daemon")
            return self.nodes.list_folders(node, prefix)
        return complete_folders(prefix)

    def create(self, request: CreateSession, *, continuation_source: str | None = None) -> Session:
        if request.account_id is not None and request.headless:
            raise Conflict("account selection is unavailable", code=ConflictCode.ACCOUNT_UNAVAILABLE)
        if request.node is not None:
            if self.nodes is None:
                raise Conflict("no node has joined this daemon")
            return self.directory.get(
                self.nodes.create(request.node, request, continuation_source=continuation_source).id
            )
        if not request.headless:
            return self.directory.local.create(request, continuation_source=continuation_source)
        if request.resume:
            raise Invalid("a headless session starts a new conversation: resume one in a terminal")
        runtime = self.directory.local.resolve_runtime(request.runtime).name
        starter = self.starters.get(runtime)
        if starter is None:
            raise Conflict(f"{runtime} cannot run headless here")
        cwd = prepare_cwd(request.cwd or self.directory.local.default_folder(), create=bool(request.create_cwd))
        started = starter.start(cwd, request.name)
        if request.prompt:  # a headless thread takes no first prompt as it starts: its first message, sent now
            try:
                self.directory.send_input(started.id, SendInput(text=request.prompt, enter=True))
            except Exception as exc:  # it runs, without it: said, never dropped unsaid
                said = f"started {started.id}, but its first prompt was not sent ({exc}): send it there"
                raise Conflict(said) from exc
        return self.directory.get(started.id)
