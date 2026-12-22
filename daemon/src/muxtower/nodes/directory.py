"""The session directory of a daemon with nodes: a node's sessions are one more source, and what a
source cannot do (a screen, input as typed, resizing, renaming, stopping) goes to the node as well.

Every daemon is built with it; one that no node has joined behaves exactly as `SessionDirectory`."""

from collections.abc import Callable, Sequence
from typing import Any, TypeVar

from muxtower.attachments.ports import Upload
from muxtower.errors import Conflict, Unavailable
from muxtower.nodes.attachments import NodeUpload
from muxtower.nodes.file import node_read as file_read
from muxtower.nodes.file import node_stat as file_stat
from muxtower.nodes.labels import MachineLabels
from muxtower.nodes.media import node_read as media_read
from muxtower.nodes.media import node_stat as media_stat
from muxtower.nodes.processes import NodeProcesses
from muxtower.nodes.shared import node_read, node_stat
from muxtower.nodes.source import NodeSource
from muxtower.sessions.directory import SessionDirectory, at_prompt, shown_is_dialog
from muxtower.sessions.files import SessionFileInfo
from muxtower.sessions.images import ImageFile
from muxtower.sessions.media import MediaInfo
from muxtower.sessions.media_reading import MediaAsk
from muxtower.sessions.models import Conversation, Session, UpdateSession
from muxtower.sessions.names import NameSeen
from muxtower.sessions.titles import Titles
from muxtower.shared.models import SharedFile
from muxtower.terminal.models import Resize, Screen, SendInput

T = TypeVar("T")


class HubDirectory(SessionDirectory):
    def __init__(self, *args: Any, nodes: NodeSource, node_processes: NodeProcesses, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.nodes = nodes
        self.node_processes = node_processes
        self.labels: MachineLabels | None = None  # the owner's machine labels, shown in place of names
        self.titles: Titles | None = None  # a rename on Claude's side too (`sessions/titles.py`)
        self.sources = [nodes, *self.sources]  # asked first: it yields what it does not run (`owns`)
        nodes.elsewhere = lambda session_id: any(s is not nodes and s.owns(session_id) for s in self.sources)

    def _decorate(self, session: Session) -> Session:
        """Also: a session no daemon runs, in a folder of the one node of its kind, is taken for that
        node's; a machine the owner named as a node is spelled as the node is."""
        session = super()._decorate(session)
        machine = session.machine
        if machine is None and session.node is None and not session.on_host:
            machine = self.node_processes.machine_for(session.cwd)
        if machine:
            machine = self.node_processes.named(machine) or machine
        label = self.labels.label(machine) if self.labels is not None else None
        if machine == session.machine and label == session.machine_label:
            return session
        return session.model_copy(update={"machine": machine, "machine_label": label})

    def _on_node(self, session_id: str) -> bool:
        """Its node has it, and it is not one kept in the archive here."""
        archived = self.archive_store is not None and self.archive_store.get(session_id) is not None
        return not archived and self.source_of(session_id) is self.nodes

    def names(self, session_id: str) -> Sequence[NameSeen]:
        if self._on_node(session_id):  # kept where it runs
            return self.nodes.names(session_id)
        return super().names(session_id)

    def conversation(
        self, session_id: str, after: int, limit: int, around: int | None = None, before: int | None = None
    ) -> Conversation:
        if self._on_node(session_id):  # its node reads it from where it is whole (its transcript)
            self.require(session_id, "conversation")
            return self.nodes.conversation(session_id, after, limit, around, before)
        return super().conversation(session_id, after, limit, around, before)

    def image(self, session_id: str, path: str) -> ImageFile:
        if self._on_node(session_id):  # read where it runs
            self.require(session_id, "conversation")
            return self.nodes.image(session_id, path)
        return super().image(session_id, path)

    def screen(self, session_id: str, history: int) -> Screen:
        if self._on_node(session_id):
            self.require(session_id, "screen")
            return self.nodes.screen(session_id, history)
        return super().screen(session_id, history)

    def watch_screen(self, session_id: str, history: int, watching: bool) -> None:
        if self.nodes.owns(session_id):
            self.nodes.watch_screen(session_id, history, watching)
        else:
            super().watch_screen(session_id, history, watching)

    def send_input(self, session_id: str, body: SendInput, *, fresh_start: bool = False, push: bool = False) -> None:
        if not self._on_node(session_id):
            return super().send_input(session_id, body, fresh_start=fresh_start, push=push)
        session = self.get(session_id)
        keys = session.capabilities.keys
        if session.offline or session.archived_at:
            raise Conflict(f"{session.node} is offline" if session.offline else "this session is archived")
        if body.key is not None and keys and body.key not in keys:
            raise Conflict(f"this session takes only these keys: {', '.join(keys)}")
        self.nodes.send_input(session_id, body)  # whole: typed into its terminal or sent as a message there

    def send_or_hold(self, session_id: str, body: SendInput) -> bool:
        body = self._with_steer_default(body)
        if not self._on_node(session_id):
            return super().send_or_hold(session_id, body)
        result = self.nodes.owner_input(session_id, body)
        if result is not None:
            return result
        # An older node can still take ordinary input, but cannot safely hold text across dialogs.
        if body.text is not None:
            session = self.get(session_id)
            if body.dialog_rule is not None or self._at_prompt(session):
                raise Conflict("update the node to send text while it shows a dialog")
            runtime = self._dialog_runtime(session)
            if runtime and runtime.config.hold_dialog_input:
                if shown_is_dialog(runtime.classify(self.nodes.screen(session_id, 0).text)):
                    raise Conflict("update the node to send text while it shows a dialog")
        self.send_input(session_id, body)
        return False

    def sent_after(self, session_id: str, mark: int) -> bool | None:
        if self._on_node(session_id):
            return None  # its node checks what it types: not known here
        return super().sent_after(session_id, mark)

    def send_if_no_dialog(self, session_id: str, body: SendInput) -> bool:
        if not self._on_node(session_id):
            return super().send_if_no_dialog(session_id, body)
        sent = self.nodes.send_if_no_dialog(session_id, body)
        if sent is not None:
            return sent
        # Older nodes accept plain input; use the state they last reported.
        session = self.get(session_id)
        if session.needs_attention or (self._dialog_runtime(session) and at_prompt(session)):
            return False
        self.send_input(session_id, body)
        return True

    def resolve_held(self, session_id: str, input_id: str, *, type_now: bool) -> None:
        if self._on_node(session_id):
            self.nodes.resolve_held_input(session_id, input_id, type_now=type_now)
        else:
            super().resolve_held(session_id, input_id, type_now=type_now)

    def upload(self, session_id: str, name: str, media_type: str) -> Upload:
        if not self._on_node(session_id):
            return super().upload(session_id, name, media_type)
        session = self.get(session_id)
        if session.offline or session.archived_at:
            raise Conflict(f"{session.node} is offline" if session.offline else "this session is archived")
        return NodeUpload(self.nodes, session_id, name, media_type)  # saved there, by its node's rules

    def shared_file(self, session_id: str, file_id: str) -> SharedFile:
        if not self._on_node(session_id):
            return super().shared_file(session_id, file_id)
        return self._reach_node(session_id, lambda: node_stat(self.nodes, session_id, file_id))

    def read_shared(self, session_id: str, file_id: str, offset: int, length: int) -> bytes:
        if not self._on_node(session_id):
            return super().read_shared(session_id, file_id, offset, length)
        return self._reach_node(session_id, lambda: node_read(self.nodes, session_id, file_id, offset, length))

    def media_info(self, session_id: str, ask: MediaAsk) -> MediaInfo:
        if not self._on_node(session_id):
            return super().media_info(session_id, ask)
        return self._reach_node(session_id, lambda: media_stat(self.nodes, session_id, ask))

    def read_media(self, session_id: str, ask: MediaAsk, offset: int, length: int) -> bytes:
        if not self._on_node(session_id):
            return super().read_media(session_id, ask, offset, length)
        return self._reach_node(session_id, lambda: media_read(self.nodes, session_id, ask, offset, length))

    def file_info(self, session_id: str, path: str) -> SessionFileInfo:
        if not self._on_node(session_id):
            return super().file_info(session_id, path)
        return self._reach_node(session_id, lambda: file_stat(self.nodes, session_id, path))

    def read_session_file(self, session_id: str, path: str, offset: int, length: int) -> bytes:
        if not self._on_node(session_id):
            return super().read_session_file(session_id, path, offset, length)
        return self._reach_node(session_id, lambda: file_read(self.nodes, session_id, path, offset, length))

    def _reach_node(self, session_id: str, ask: Callable[[], T]) -> T:
        """Asked of its node; Conflict when the node cannot be reached now (offline, or its link fails)."""
        session = self.get(session_id)
        if session.offline:
            raise Conflict(f"{session.node} is offline")
        try:
            return ask()
        except Unavailable as exc:
            raise Conflict(f"{session.node} cannot be reached now: {exc}") from exc

    def resize(self, session_id: str, body: Resize) -> None:
        if self._on_node(session_id):
            self.require(session_id, "resize")
            self.nodes.resize(session_id, body)
        else:
            super().resize(session_id, body)

    def release_size(self, session_id: str) -> None:
        if not self._on_node(session_id):
            super().release_size(session_id)
        elif self.get(session_id).capabilities.resize:
            self.nodes.release_size(session_id)

    def update(self, session_id: str, patch: UpdateSession) -> Session:
        if self._on_node(session_id):
            updated = self._decorate(self.nodes.update(session_id, patch))
        else:
            updated = super().update(session_id, patch)
        if patch.name is not None and self.titles is not None:  # its name on Claude's side too
            self.titles.renamed(self.find(session_id) or updated, patch.name)
        return updated

    def terminate(self, session_id: str) -> None:
        if self._on_node(session_id) and not (self.archive_store and self.archive_store.get(session_id)):
            self.require(session_id, "terminate")
            self.nodes.terminate(session_id)
        else:
            super().terminate(session_id)
