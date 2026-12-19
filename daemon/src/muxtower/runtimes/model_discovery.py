"""Non-blocking discovery of models available to each runtime on this machine.

Each runtime TOML may declare a generic `model_discovery` strategy:
- `cli-table`: runs `[binary, *models_command]` and parses `<id>  <Label>` lines (strips ANSI and spinner `\\r`).
- `cli-lines`: runs `[binary, *models_command]` and parses one model id per line (e.g. `provider/model`).
- `models-cache-json`: reads `models_cache.json` inside the runtime's `agent_home` (`agents/home.py`).

`ModelCatalog` caches results in memory with a TTL and runs discovery on a background thread so `GET /v1/runtimes`
and node links never block on CLI startup or network calls; shipped/user TOML `[[models]]` always serve as an
immediate baseline and fallback."""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import threading
import time
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from muxtower.agents.home import agent_home
from muxtower.runtimes.models import ModelInfo

if TYPE_CHECKING:
    from muxtower.runtimes.spec import RuntimeConfig

logger = logging.getLogger("muxtower.runtimes.models")

ANSI_RE = re.compile(r"\x1b\[[0-9;:?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,199}$")
COMMAND_TIMEOUT_SECONDS = 8.0
DEFAULT_TTL_SECONDS = 600.0
FAILURE_RETRY_SECONDS = 60.0

Discoverer = Callable[["RuntimeConfig", Path | None], list[ModelInfo]]


def _clean_lines(raw: str) -> list[str]:
    """Strips ANSI escapes and keeps only the final carriage-return frame of each line (dropping spinners)."""
    cleaned: list[str] = []
    for line in raw.splitlines():
        frame = line.rsplit("\r", 1)[-1]
        text = ANSI_RE.sub("", frame).strip()
        if text:
            cleaned.append(text)
    return cleaned


def parse_cli_table(raw: str) -> list[ModelInfo]:
    """Parses `<id>  <label>` (or bare `<id>`) rows emitted by a CLI `models` subcommand."""
    seen: set[str] = set()
    out: list[ModelInfo] = []
    for line in _clean_lines(raw):
        parts = re.split(r"\s{2,}|\t+", line, maxsplit=1)
        model_id = parts[0].strip()
        if not MODEL_ID_RE.fullmatch(model_id) or model_id in seen:
            continue
        label = parts[1].strip() if len(parts) > 1 and parts[1].strip() else model_id
        seen.add(model_id)
        out.append(ModelInfo(id=model_id, label=label))
    return out


def parse_cli_lines(raw: str) -> list[ModelInfo]:
    """Parses one model id per line (e.g. `provider/model`) emitted by a CLI `models` subcommand."""
    seen: set[str] = set()
    out: list[ModelInfo] = []
    for line in _clean_lines(raw):
        token = line.split()[0]
        if not MODEL_ID_RE.fullmatch(token) or token in seen:
            continue
        seen.add(token)
        out.append(ModelInfo(id=token, label=token))
    return out


def parse_models_cache_json(text: str) -> list[ModelInfo]:
    """Parses a local `models_cache.json` written by a CLI inside its agent home."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    entries = data.get("models") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        return []
    seen: set[str] = set()
    out: list[ModelInfo] = []
    for entry in entries:
        if isinstance(entry, str):
            model_id, label = entry.strip(), entry.strip()
        elif isinstance(entry, dict):
            if entry.get("visibility") == "hide" or entry.get("supported_in_api") is False:
                continue
            raw_id = entry.get("slug") or entry.get("id") or entry.get("model")
            if not isinstance(raw_id, str):
                continue
            model_id = raw_id.strip()
            raw_label = entry.get("display_name") or entry.get("name") or model_id
            label = raw_label.strip() if isinstance(raw_label, str) and raw_label.strip() else model_id
        else:
            continue
        if not MODEL_ID_RE.fullmatch(model_id) or model_id in seen:
            continue
        seen.add(model_id)
        out.append(ModelInfo(id=model_id, label=label))
    return out


def _run_models_command(config: RuntimeConfig) -> str | None:
    if not config.models_command:
        return None
    binary = shutil.which(config.binary)
    if not binary:
        return None
    try:
        result = subprocess.run(  # noqa: S603 - binary and subcommand from runtime registry, no shell
            [binary, *config.models_command],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.debug("model discovery for %s failed: %s", config.name, exc)
        return None
    return result.stdout if result.returncode == 0 else None


def _discover_cli_table(config: RuntimeConfig, _home: Path | None) -> list[ModelInfo]:
    out = _run_models_command(config)
    return parse_cli_table(out) if out else []


def _discover_cli_lines(config: RuntimeConfig, _home: Path | None) -> list[ModelInfo]:
    out = _run_models_command(config)
    return parse_cli_lines(out) if out else []


def _discover_models_cache_json(config: RuntimeConfig, home: Path | None) -> list[ModelInfo]:
    root = agent_home(config, home=home)
    if root is None:
        return []
    cache_file = root / "models_cache.json"
    try:
        if not cache_file.is_file():
            return []
        return parse_models_cache_json(cache_file.read_text(encoding="utf-8"))
    except OSError as exc:
        logger.debug("reading %s failed: %s", cache_file, exc)
        return []


MODEL_DISCOVERERS: dict[str, Discoverer] = {
    "cli-table": _discover_cli_table,
    "cli-lines": _discover_cli_lines,
    "models-cache-json": _discover_models_cache_json,
}


def read_cli_defaults(config: RuntimeConfig, *, home: Path | None = None) -> tuple[str | None, str | None]:
    """Reads the runtime's own CLI default (model, effort) from its `launch_defaults` file under `agent_home`."""
    spec = config.launch_defaults
    if spec is None:
        return None, None
    root = agent_home(config, home=home)
    if root is None:
        return None, None
    path = root / spec.file
    try:
        if not path.is_file():
            return None, None
        raw = path.read_text(encoding="utf-8")
        data = tomllib.loads(raw) if spec.format == "toml" else json.loads(raw)
    except (OSError, ValueError):
        return None, None
    if not isinstance(data, dict):
        return None, None

    def _pick(key: str | None) -> str | None:
        if not key:
            return None
        val = data.get(key)
        if isinstance(val, str) and (cleaned := val.strip()):
            return cleaned
        return None

    return _pick(spec.model_key), _pick(spec.effort_key)


def merge_models(discovered: list[ModelInfo], static: list[ModelInfo]) -> list[ModelInfo]:
    """Combines discovered models (first) with static TOML presets, deduplicating by `id`."""
    seen: set[str] = set()
    merged: list[ModelInfo] = []
    for item in (*discovered, *static):
        if item.id not in seen:
            seen.add(item.id)
            merged.append(item)
    return merged


class ModelCatalog:
    """In-memory cached model discovery for runtimes, refreshed asynchronously in the background."""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        home: Path | None = None,
        on_change: Callable[[], None] | None = None,
        enabled: bool = True,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.home = home
        self.on_change = on_change
        self.enabled = enabled
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[float, list[ModelInfo]]] = {}
        self._inflight: set[str] = set()

    def models_for(self, config: RuntimeConfig) -> list[ModelInfo]:
        static = [ModelInfo(id=m.id, label=m.label) for m in config.models]
        if not self.enabled or not config.model_discovery or config.model_discovery not in MODEL_DISCOVERERS:
            return static
        now = time.monotonic()
        need_refresh = False
        with self._lock:
            cached = self._cache.get(config.name)
            discovered = cached[1] if cached else []
            if config.name not in self._inflight and (cached is None or now >= cached[0]):
                self._inflight.add(config.name)
                need_refresh = True
        if need_refresh:
            self._spawn_refresh(config)
        return merge_models(discovered, static)

    def warm(self, configs: list[RuntimeConfig]) -> None:
        """Triggers non-blocking background discovery for every configured runtime."""
        if not self.enabled:
            return
        for config in configs:
            self.models_for(config)

    def _spawn_refresh(self, config: RuntimeConfig) -> None:
        thread = threading.Thread(
            target=self._refresh_one,
            args=(config,),
            name=f"muxtower-models-{config.name}",
            daemon=True,
        )
        thread.start()

    def _refresh_one(self, config: RuntimeConfig) -> None:
        discoverer = MODEL_DISCOVERERS.get(config.model_discovery or "")
        found: list[ModelInfo] = []
        ok = False
        try:
            if discoverer is not None:
                found = discoverer(config, self.home)
                ok = True
        except Exception:  # noqa: BLE001 - discovery must never crash the daemon
            logger.debug("unexpected error discovering models for %s", config.name, exc_info=True)
        finally:
            now = time.monotonic()
            changed = False
            with self._lock:
                prev = self._cache.get(config.name)
                prev_models = prev[1] if prev else []
                # Keep previous non-empty list if a transient failure/offline fetch returned empty.
                next_models = found if found else prev_models
                retry_at = now + (self.ttl_seconds if (ok and found) else FAILURE_RETRY_SECONDS)
                self._cache[config.name] = (retry_at, next_models)
                self._inflight.discard(config.name)
                changed = next_models != prev_models
            if changed and self.on_change is not None:
                try:
                    self.on_change()
                except Exception:  # noqa: BLE001
                    logger.debug("model catalog on_change callback failed", exc_info=True)
