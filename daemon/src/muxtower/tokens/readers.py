"""Usage readers: an agent's log lines → the model responses it records (tokens by kind) and its context now.
Keyed by format (a runtime's `[usage] reader`), never by runtime.

- `claude-transcript`: an assistant line's `message.usage`. One response is written on several lines (one per
  content block, while it streams, around tool uses), all with its message id (or request id): it is one
  response, its last line's numbers. Its context is that response's input: uncached + cache read + cache write.
  A compaction boundary (a `system` line, subtype `compact_boundary`) leaves the context unknown until the next
  response. An automatic one (`compactMetadata.trigger` "auto"; `preTokens` the context it compacted at, both
  checked against the Agent SDK 0.3.346 that ships with Claude Code 2.1.346 and a real row) is where this agent
  compacts that model, observed: the model of the last response before it, else of the next. The latest replaces
  any earlier one; a later context larger than it in this log, before the next, proves it wrong (it is dropped).
  One marked `precomputed` (a summary made ahead, put in where the context had got to, seen near the window) is
  not where it was set to compact: not observed. The other keys are not read, and some lines lack some.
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
    contexts_in_responses: bool

    def feed(self, line: bytes) -> Response | None: ...
    def reading(self) -> Reading | None: ...
    def observed(self) -> dict[str, tuple[int, datetime]]: ...  # model → the context its last auto compaction was at
    def state(self) -> dict[str, Any]: ...


@dataclass
class Compaction:
    tokens: int  # the context it compacted at
    at: datetime
    after: int = 0  # the largest context since, in this log: past `tokens`, it is proved wrong


def _compactions(said: object, reading: Reading | None) -> dict[str, Compaction]:
    found = {}
    for model, seen in (said or {}).items() if isinstance(said, dict) else ():
        if isinstance(seen, dict) and (tokens := _int(seen.get("tokens"))):
            at, after = _when(seen.get("at")), _int(seen.get("after"))
            if "after" not in seen and reading and reading.model == model and reading.at > at:  # kept by 0.1.296
                after = reading.tokens or 0  # or before: what is known of the context since is the last one
            found[str(model)] = Compaction(tokens, at, after)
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
    contexts_in_responses = True  # a response's input is its request's context: the largest is the session's
    # A line that names neither is not parsed: most of a transcript is tool results, never read for usage.
    WANTED = (b'"usage"', b"compact_boundary")

    def __init__(self, state: dict[str, Any] | None = None) -> None:
        said = state or {}
        self._reading: Reading | None = None
        if isinstance(said.get("tokens"), int) or said.get("at"):
            self._reading = Reading(said.get("tokens"), _when(said.get("at")), said.get("model"))
        self._compactions = _compactions(said.get("observed"), self._reading)
        pending = said.get("pending")  # an automatic compaction before any response: its model is the next one's
        self._pending = (
            Compaction(_int(pending.get("tokens")), _when(pending.get("at")))
            if isinstance(pending, dict) and _int(pending.get("tokens"))
            else None
        )

    def feed(self, line: bytes) -> Response | None:
        if not any(word in line for word in self.WANTED):
            return None
        payload = _json(line)
        if payload is None or payload.get("isSidechain"):
            return None
        if payload.get("type") == "system" and payload.get("subtype") == "compact_boundary":
            self._compacted(payload)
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
        if response.model:
            if self._pending is not None:
                self._compactions[response.model], self._pending = self._pending, None
            if (seen := self._compactions.get(response.model)) is not None:
                seen.after = max(seen.after, response.request_input)
        return response

    def _compacted(self, payload: dict[str, Any]) -> None:
        at, model = _when(payload.get("timestamp")), self._reading.model if self._reading else None
        self._reading = Reading(None, at, model)
        meta = payload.get("compactMetadata")
        if not isinstance(meta, dict) or meta.get("trigger") != "auto" or meta.get("precomputed") is True:
            return
        if not (tokens := _int(meta.get("preTokens", meta.get("pre_tokens")))):
            return
        if model:
            self._compactions[model] = Compaction(tokens, at)
        else:
            self._pending = Compaction(tokens, at)

    def reading(self) -> Reading | None:
        return self._reading

    def observed(self) -> dict[str, tuple[int, datetime]]:
        return {m: (c.tokens, c.at) for m, c in self._compactions.items() if c.after <= c.tokens}

    def state(self) -> dict[str, Any]:
        r = self._reading
        found: dict[str, Any] = {"tokens": r.tokens, "at": r.at.isoformat(), "model": r.model} if r else {}
        if self._compactions:
            found["observed"] = {
                m: {"tokens": c.tokens, "at": c.at.isoformat(), "after": c.after} for m, c in self._compactions.items()
            }
        if self._pending is not None:
            found["pending"] = {"tokens": self._pending.tokens, "at": self._pending.at.isoformat()}
        return found


TOTALS = ("input_tokens", "cached_input_tokens", "output_tokens")


class CodexRolloutReader:
    contexts_in_responses = False  # a response is a step between running totals, maybe of several requests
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
