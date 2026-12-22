"""Building the optional adapters and services from settings: what is on, and with which backend."""

import logging
import secrets
import shutil
from collections.abc import Callable
from pathlib import Path

from muxtower.agents.accounts import signed_in
from muxtower.asr.openai_compatible import OpenAICompatibleTranscriber
from muxtower.asr.service import AsrService
from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.auth.repository import SqliteTokenRepository
from muxtower.auth.service import TokenService
from muxtower.concierge.default import VERSION as CONCIERGE_VERSION
from muxtower.concierge.default import upgrade_default
from muxtower.config import Settings
from muxtower.infra.db import Database
from muxtower.runtimes.spec import Runtime
from muxtower.sessions.ports import LoopedSource
from muxtower.sources.codex.adapter import CodexAppServer, SharedAppServer, default_socket, shared_socket
from muxtower.sources.codex.service import CodexSource
from muxtower.sources.codex.shared import SharedCodexSource
from muxtower.sources.codex.store import FileThreadStore
from muxtower.sources.remote_control.service import RemoteControlSource
from muxtower.summaries.cli import SUMMARIZERS
from muxtower.summaries.ports import Summarizer
from muxtower.summaries.repository import SqliteSummaryRepository
from muxtower.summaries.service import SummaryService

logger = logging.getLogger("muxtower")


def local_cli_token(settings: Settings) -> str:
    """Token the `muxtower` command uses to talk to a daemon on the same machine (file mode 0600)."""
    path = settings.state_dir / "cli-token"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_urlsafe(32))
        path.chmod(0o600)
    return path.read_text().strip()


def build_token_service(settings: Settings, db: Database | None = None) -> TokenService:
    db = db or Database(settings.db_path)
    db.migrate(after={CONCIERGE_VERSION: upgrade_default(settings)})  # an upgrade never starts a concierge
    extra = {CLI_TOKEN_NAME: local_cli_token(settings)}
    guessable = set()
    if settings.pairing.shared_token:
        extra["shared"] = settings.pairing.shared_token
        guessable.add("shared")  # the owner wrote it: any strength
    return TokenService(SqliteTokenRepository(db), extra, frozenset(guessable))


def build_remote_control(settings: Settings, home: Path | None) -> RemoteControlSource | None:
    """`home`: the Claude Code runtime's (`agent_home`), where its credentials are unless the config names them."""
    rc = settings.remote_control
    if not rc.enabled:
        return None
    from muxtower.sources.remote_control.adapter import AnthropicRemoteControl  # only when enabled

    default = home / ".credentials.json" if home else None
    return RemoteControlSource(AnthropicRemoteControl(rc.credentials_path, rc.config_path, default), rc.environments)


def summarizing_runtimes(runtimes: dict[str, Runtime]) -> dict[str, str]:
    """Each runtime that can summarize (its TOML declares a `summarizer`): name → label."""
    return {name: rt.config.display_label for name, rt in runtimes.items() if rt.config.summarizer}


def runtime_usable(runtime: Runtime) -> bool:
    """Installed here (its binary on the daemon's PATH) and signed in (`agents/accounts.py` signed_in)."""
    return shutil.which(runtime.config.binary) is not None and signed_in(runtime.config)


def first_usable(runtimes: dict[str, Runtime], names: dict[str, str]) -> str | None:
    """The first of `names` (in their order) that is a runtime installed and signed in here: what turning on a
    choice of runtimes picks (summaries.provider's switch). None: none here."""
    return next((n for n in names if n in runtimes and runtime_usable(runtimes[n])), None)


def summarizer_of(settings: Settings, runtimes: dict[str, Runtime]) -> Summarizer | None:
    """The summarizer `summaries.provider` names (a runtime; its TOML's `summarizer` says how its CLI is run).
    None: off, or one that names no runtime with a summarizer (logged)."""
    cfg = settings.summaries
    if cfg.provider == "off":
        return None
    runtime = runtimes.get(cfg.provider)
    adapter = runtime.config.summarizer if runtime else None
    if runtime is None or adapter is None:
        can = ", ".join(summarizing_runtimes(runtimes)) or "none"
        logger.error("summaries off: provider %r is no runtime that summarizes (these do: %s)", cfg.provider, can)
        return None
    workdir = settings.state_dir / "summarizer"  # empty: no project instructions for the summarizer
    return SUMMARIZERS[adapter](workdir, cfg.binary or runtime.config.binary, cfg.model, cfg.timeout_seconds)


def build_summaries(settings: Settings, db: Database, runtimes: dict[str, Runtime]) -> SummaryService:
    """Replies summarized by `summaries.provider`'s runtime (`summarizer_of`)."""
    return SummaryService(summarizer_of(settings, runtimes), SqliteSummaryRepository(db), settings.summaries.min_chars)


def build_asr(settings: Settings) -> AsrService:
    cfg = settings.asr
    key = cfg.key()
    if cfg.provider == "off":
        return AsrService(None, cfg.language)
    if not key:
        logger.warning("asr.provider is %s but no API key is set; voice is off", cfg.provider)
        return AsrService(None, cfg.language)
    return AsrService(OpenAICompatibleTranscriber(cfg.provider, key, cfg.model), cfg.language, cfg.prompt)


def build_codex(settings: Settings) -> CodexSource | None:
    """Codex threads run headless in muxtower's own app-server, when on and Codex is installed."""
    cfg = settings.codex
    if not cfg.headless or shutil.which(cfg.binary) is None:
        return None
    home = settings.state_dir / "codex"
    server = CodexAppServer(cfg.binary, default_socket(settings.state_dir), home / "app-server.log")
    options = {
        "sandbox": cfg.sandbox,
        "approvalPolicy": cfg.approval_policy,
        **({"model": cfg.model} if cfg.model else {}),
    }
    return CodexSource(server, FileThreadStore(home / "threads.json"), options)


def build_sources(settings: Settings, home_of: Callable[[str], Path | None]) -> list[LoopedSource]:
    """The sources with a loop of their own, each by its config section (`[codex]`: headless and shared,
    the a4 exception), each told the home of the runtime it declares (`runtime`)."""
    found = [build_codex(settings), build_codex_shared(settings, home_of(CodexSource.runtime))]
    return [source for source in found if source is not None]


def build_codex_shared(settings: Settings, home: Path | None) -> SharedCodexSource | None:
    """The Codex threads of this machine's own Codex clients, when asked for and Codex is installed. `home`:
    the Codex runtime's home (none: no shared app-server to find)."""
    cfg = settings.codex
    if not cfg.shared or home is None or shutil.which(cfg.binary) is None:
        return None
    return SharedCodexSource(SharedAppServer(shared_socket(home), cfg.binary))
