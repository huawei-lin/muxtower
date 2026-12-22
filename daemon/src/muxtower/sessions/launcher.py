"""Starting a session: in a tmux session of muxtower's own, or without a terminal in a source that runs
its runtime so (`HeadlessStarter`: Codex in muxtower's own app-server)."""

import shutil
from typing import Protocol

from muxtower.errors import Conflict, ConflictCode, Invalid
from muxtower.runtimes.model_discovery import read_cli_defaults
from muxtower.runtimes.models import EffortInfo, ModelInfo, RuntimeInfo
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.folders import complete_folders
from muxtower.sessions.launch import normalize_effort, normalize_model, prepare_cwd
from muxtower.sessions.models import CreateSession, Session
from muxtower.sessions.ports import HeadlessStarter
from muxtower.terminal.models import SendInput


class NodeStarter(Protocol):
    def create(
        self,
        name: str,
        request: CreateSession,
        *,
        continuation_source: str | None = None,
        remember_prefs: bool = False,
    ) -> Session: ...
    def list_folders(self, name: str, prefix: str) -> list[str]: ...


def model_of_label(named: str, models: list[ModelInfo], efforts: set[str]) -> tuple[str | None, str | None]:
    """The listed model a CLI's own settings name (by label, or by id), and the effort its id ends with when
    named by label; (None, None) when none is: a label is never passed as `--model`."""
    for model in models:
        if named == model.label:
            tail = model.id.rsplit("-", 1)[-1]
            return model.id, tail if tail in efforts else None
        if named == model.id:
            return model.id, None
    return None, None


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
        local = self.directory.local
        prefs = local.launch_prefs.all() if local.launch_prefs is not None else {}
        catalog = local.model_catalog
        out: list[RuntimeInfo] = []
        for rt in local.runtimes.values():
            pref = prefs.get(rt.name)
            if catalog is not None:
                models, discovered = catalog.lookup(rt.config)
            else:
                models, discovered = [ModelInfo(id=m.id, label=m.label) for m in rt.config.models], False
            efforts = [EffortInfo(id=e.id, label=e.label) for e in rt.config.effort_levels]
            effort_ids = {e.id for e in efforts}
            cli_model, cli_effort = read_cli_defaults(rt.config, home=catalog.home if catalog is not None else None)
            labelled_effort = None
            if rt.config.launch_defaults and rt.config.launch_defaults.folder and cli_model:
                cli_model, labelled_effort = model_of_label(cli_model, models, effort_ids)
            default_model = (
                (pref.model if pref and pref.model else None)
                or cli_model
                or (models[0].id if discovered and models else None)
                or rt.config.default_model
                or (models[0].id if models else None)
            )
            default_effort = next(
                (
                    candidate
                    for candidate in (
                        pref.effort if pref and pref.effort else None,
                        cli_effort,
                        labelled_effort if default_model == cli_model else None,
                        rt.config.default_effort,
                        efforts[0].id if efforts else None,
                    )
                    if candidate and candidate in effort_ids
                ),
                None,
            )
            out.append(
                RuntimeInfo(
                    name=rt.name,
                    label=rt.config.display_label,
                    icon=rt.icon.id if rt.icon else None,
                    binary=rt.config.binary,
                    available=shutil.which(rt.config.binary) is not None,
                    has_hooks=rt.config.hooks is not None,
                    headless=rt.name in self.starters,
                    permission_modes=[m.info() for m in rt.config.permission_modes],
                    default_mode=local.launch_defaults(rt.name)[0],
                    supports_model=bool(rt.config.model_args) or rt.name in self.starters,
                    models=models,
                    default_model=default_model,
                    effort_levels=efforts,
                    default_effort=default_effort,
                )
            )
        return out

    def list_folders(self, prefix: str = "", node: str | None = None) -> list[str]:
        if node is not None:
            if self.nodes is None:
                raise Conflict("no node has joined this daemon")
            return self.nodes.list_folders(node, prefix)
        return complete_folders(prefix)

    def create(
        self,
        request: CreateSession,
        *,
        continuation_source: str | None = None,
        remember_prefs: bool = False,
    ) -> Session:
        if request.account_id is not None and request.headless:
            raise Conflict("account selection is unavailable", code=ConflictCode.ACCOUNT_UNAVAILABLE)
        if request.node is not None:
            if self.nodes is None:
                raise Conflict("no node has joined this daemon")
            return self.directory.get(
                self.nodes.create(
                    request.node,
                    request,
                    continuation_source=continuation_source,
                    remember_prefs=remember_prefs,
                ).id
            )
        if not request.headless:
            return self.directory.local.create(
                request,
                continuation_source=continuation_source,
                remember_prefs=remember_prefs,
            )
        if request.resume:
            raise Invalid("a headless session starts a new conversation: resume one in a terminal")
        rt = self.directory.local.resolve_runtime(request.runtime)
        starter = self.starters.get(rt.name)
        if starter is None:
            raise Conflict(f"{rt.name} cannot run headless here")
        model = normalize_model(rt.config, request.model, headless=True)
        effort = normalize_effort(rt.config, request.effort, headless=True)
        cwd = prepare_cwd(request.cwd or self.directory.local.default_folder(), create=bool(request.create_cwd))
        started = starter.start(cwd, request.name, model=model or None, effort=effort or None)
        prefs = self.directory.local.launch_prefs
        if remember_prefs and prefs is not None and (model is not None or effort is not None):
            prefs.save(rt.name, model=model, effort=effort)
        if request.prompt:  # a headless thread takes no first prompt as it starts: its first message, sent now
            try:
                self.directory.send_input(started.id, SendInput(text=request.prompt, enter=True))
            except Exception as exc:  # it runs, without it: said, never dropped unsaid
                said = f"started {started.id}, but its first prompt was not sent ({exc}): send it there"
                raise Conflict(said) from exc
        return self.directory.get(started.id)
