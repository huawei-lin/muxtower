"""Usage readers: an agent's log lines → the model responses it records (tokens by kind) and its context now.
Keyed by format (a runtime's `[usage] reader`), never by runtime.

- `claude-transcript`: an assistant line's `message.usage`. One response is written on several lines (one per
  content block, while it streams, around tool uses), all with its message id (or request id): it is one
  response, its last line's numbers. Its context is that response's input: uncached + cache read + cache write.
  A compaction boundary leaves the context unknown until the next response; an automatic one
  (`compactMetadata.trigger` "auto", checked against the Agent SDK 0.3.346 that ships with Claude Code 2.1.346:
  `trigger: 'manual' | 'auto'`, `pre_tokens`, the transcript's row spelling it camelCase) records the context it
  compacted at (`preTokens`) for the model of the last response: where this agent compacts that model, observed.
  Subagent (sidechain) lines are not read: subagents are not counted.
- `codex-rollout`: `token_count` events carry the thread's running totals, so a response is the step from the
  totals before (never a sum of snapshots); a snapshot no larger than the last is one already counted. Its input
  holds its cached part. The context is the last request's input (`last_token_usage`), the window
  `model_context_window`, where the event gives them.

A reader keeps what it needs to go on after a restart in `state` (JSON), stored with the file's offset."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol


@dataclass
class Response:
    id: str  # the same response, however often its log repeats it
    at: datetime
    model: str | None
    input: int  # uncached input
    cache_read: int
    cache_write: int
    output: int

    @property
    def request_input(self) -> int:
        return self.input + self.cache_read + self.cache_write


@dataclass
class Reading:
    """The context of the conversation after its last response: what its next request starts from."""

    tokens: int | None  # None: unknown (a compaction since, before a response)
    at: datetime
    model: str | None
    window: int | None = None  # the model's window, where the log says it


class UsageReader(Protocol):
    subagents_counted: bool

    def feed(self, line: bytes) -> Response | None: ...
    def reading(self) -> Reading | None: ...
    def observed(self) -> dict[str, tuple[int, datetime]]: ...  # model → the context its last auto compaction was at
    def state(self) -> dict[str, Any]: ...


def _observed(said: object) -> dict[str, tuple[int, datetime]]:
    found = {}
    for model, seen in (said or {}).items() if isinstance(said, dict) else ():
        if isinstance(seen, dict) and _int(seen.get("tokens")):
            found[str(model)] = (_int(seen.get("tokens")), _when(seen.get("at")))
    return found


def _when(value: object) -> datetime:
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except ValueError:
            pass
    return datetime.now(UTC)


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _json(line: bytes) -> dict[str, Any] | None:
    try:
        payload = json.loads(line)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


class ClaudeTranscriptReader:
    subagents_counted = False
    # A line that names neither is not parsed: most of a transcript is tool results, never read for usage.
    WANTED = (b'"usage"', b"compact_boundary")

    def __init__(self, state: dict[str, Any] | None = None) -> None:
        said = state or {}
        self._reading: Reading | None = None
        if isinstance(said.get("tokens"), int) or said.get("at"):
            self._reading = Reading(said.get("tokens"), _when(said.get("at")), said.get("model"))
        self._observed = _observed(said.get("observed"))

    def feed(self, line: bytes) -> Response | None:
        if not any(word in line for word in self.WANTED):
            return None
        payload = _json(line)
        if payload is None or payload.get("isSidechain"):
            return None
        if payload.get("type") == "system" and payload.get("subtype") == "compact_boundary":
            at, model = _when(payload.get("timestamp")), self._reading.model if self._reading else None
            meta = payload.get("compactMetadata")
            if isinstance(meta, dict) and meta.get("trigger") == "auto" and model:
                if tokens := _int(meta.get("preTokens", meta.get("pre_tokens"))):
                    self._observed[model] = (tokens, at)
            self._reading = Reading(None, at, model)
            return None
        message = payload.get("message")
        if payload.get("type") != "assistant" or not isinstance(message, dict):
            return None
        usage, model = message.get("usage"), message.get("model")
        key = message.get("id") or payload.get("requestId")
        if not isinstance(usage, dict) or not isinstance(key, str) or model == "<synthetic>":
            return None
        response = Response(
            id=key, at=_when(payload.get("timestamp")), model=model if isinstance(model, str) else None,
            input=_int(usage.get("input_tokens")), cache_read=_int(usage.get("cache_read_input_tokens")),
            cache_write=_int(usage.get("cache_creation_input_tokens")), output=_int(usage.get("output_tokens")),
        )  # fmt: skip
        self._reading = Reading(response.request_input, response.at, response.model)
        return response

    def reading(self) -> Reading | None:
        return self._reading

    def observed(self) -> dict[str, tuple[int, datetime]]:
        return dict(self._observed)

    def state(self) -> dict[str, Any]:
        r = self._reading
        found: dict[str, Any] = {"tokens": r.tokens, "at": r.at.isoformat(), "model": r.model} if r else {}
        if self._observed:
            found["observed"] = {m: {"tokens": t, "at": at.isoformat()} for m, (t, at) in self._observed.items()}
        return found


TOTALS = ("input_tokens", "cached_input_tokens", "output_tokens")


class CodexRolloutReader:
    subagents_counted = False
    WANTED = (b"token_count", b"turn_context")  # the only lines read: the rest is not parsed

    def __init__(self, state: dict[str, Any] | None = None) -> None:
        said = state or {}
        last = said.get("totals")
        self._totals: dict[str, int] = {k: _int(last.get(k)) for k in TOTALS} if isinstance(last, dict) else {}
        self._model: str | None = said.get("model")
        self._reading: Reading | None = None
        if said.get("at"):
            self._reading = Reading(said.get("tokens"), _when(said.get("at")), self._model, said.get("window"))

    def feed(self, line: bytes) -> Response | None:
        if not any(word in line for word in self.WANTED):
            return None
        payload = _json(line)
        body = payload.get("payload") if payload else None
        if payload is None or not isinstance(body, dict):
            return None
        if payload.get("type") == "turn_context" and isinstance(body.get("model"), str):
            self._model = body["model"]
            return None
        info = body.get("info")
        if payload.get("type") != "event_msg" or body.get("type") != "token_count" or not isinstance(info, dict):
            return None
        at = _when(payload.get("timestamp"))
        last, window = info.get("last_token_usage"), info.get("model_context_window")
        if isinstance(last, dict):
            self._reading = Reading(_int(last.get("input_tokens")), at, self._model, _int(window) or None)
        total = info.get("total_token_usage")
        if not isinstance(total, dict):
            return None
        now = {k: _int(total.get(k)) for k in TOTALS}
        before = self._totals
        if before and sum(now.values()) <= sum(before.values()):
            return None  # this snapshot, or an earlier one, again: counted
        self._totals = now
        delta = {k: max(0, now[k] - before.get(k, 0)) for k in TOTALS}
        cached = min(delta["cached_input_tokens"], delta["input_tokens"])
        return Response(
            id=f"total:{sum(now.values())}", at=at, model=self._model, input=delta["input_tokens"] - cached,
            cache_read=cached, cache_write=0, output=delta["output_tokens"],
        )  # fmt: skip

    def reading(self) -> Reading | None:
        return self._reading

    def observed(self) -> dict[str, tuple[int, datetime]]:
        return {}  # none read from its rollout

    def state(self) -> dict[str, Any]:
        found: dict[str, Any] = {"totals": self._totals, "model": self._model}
        if r := self._reading:
            found.update(tokens=r.tokens, at=r.at.isoformat(), window=r.window)
        return found


USAGE_READERS: dict[str, Callable[[dict[str, Any] | None], UsageReader]] = {
    "claude-transcript": ClaudeTranscriptReader,
    "codex-rollout": CodexRolloutReader,
}
