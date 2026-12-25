"""Usage readers: an agent's log lines → the model responses it records (tokens by kind) and its context now.
Keyed by format (a runtime's `[usage] reader`), never by runtime.

- `claude-transcript`: an assistant line's `message.usage`. One response is written on several lines (one per content
  block, while it streams, around tool uses), all with its message id (or request id): it is one response, its last
  line's numbers. Its context is that response's input: uncached + cache read + cache write. How long its prompt cache
  lives: `usage.cache_creation` (`ephemeral_5m_input_tokens`, `ephemeral_1h_input_tokens`, named in Claude Code
  2.1.346) of the latest response that wrote, the shorter where it wrote both (`cache_ttl`). A compaction boundary (a
  `system` line, subtype `compact_boundary`) leaves the context unknown until the next response, whose context is a
  fresh start's size after it (`fresh`). An automatic one (`compactMetadata.trigger` "auto"; `preTokens` the context
  it compacted at, both checked against the Agent SDK 0.3.346 that ships with Claude Code 2.1.346 and a real row) is
  where this agent compacts that model, observed: the model of the last response before it, else of the next. The
  latest replaces any earlier one; a later context larger than it in this log, before the next, proves it wrong (it is
  dropped). One marked `precomputed` (a summary made ahead, put in where the context had got to, seen near the window)
  is not where it was set to compact: not observed. The other keys are not read, and some lines lack some. Subagent
  (sidechain) lines are not read: subagents are not counted.
- `codex-rollout`: `token_count` events carry the thread's running totals, so a response is the step from the
  totals before (never a sum of snapshots); a snapshot no larger than the last is one already counted. Its input
  holds its cached part. The context is the last request's input (`last_token_usage`), the window
  `model_context_window`, where the event gives them.

- The model in use (`in_use`), with its reasoning effort, by each format: Claude Code's assistant lines say both
  (`message.model`, `effort`, seen in 2.1.347 to 2.1.356), and what /model and /effort answered, logged as they ran,
  names the model as people read it ("Opus 5.6") or the effort (2.1.356; its model shortcut logs nothing); Codex's
  `turn_context` (`model`, `effort`) and its `thread_settings_applied` event (`model`, `reasoning_effort`), which also
  comes as soon as the owner changes either (0.179.0); an Antigravity model's name ends in its effort
  ("gemini-4-carbon-high", 1.6.3: `agy models`); an OpenCode message has its `variant` ("default": none chosen;
  1.18.30, its source). A line without an effort says its model has none, or that its agent is older.

- `opencode-store`: OpenCode keeps its conversations in SQLite (`opencode.db`), not in a log, so this reader's
  `source` is "store": it is handed a session's parts in the order they were first written, from a cursor
  (`sources/opencode/store_db.read_usage`: read-only, under its authorizer, one snapshot per read). Each model call
  ("step") leaves a `step-finish` part with that call's `tokens` (input uncached, output visible, reasoning apart,
  cache read and write) and `cost`; its message (`modelID`, `providerID`) says the model. A response is one such
  part (its id); its output counts the reasoning, billed as output; its model is "providerID/modelID" (one model
  id is another model's limits and prices under another provider). Its context is that call's whole size, the
  sum of its input, both caches, output and reasoning: what OpenCode's own overflow check compares when it
  decides to compact (its `tokens.total` where the provider gave one, else the sum without the reasoning). The
  sum, never `total`: `total` is each provider's own, and the sum is the same where it counts as the AI SDK
  does (input with its caches, plus output with its reasoning). So its context, its observed compaction and its
  peaks are that one measure, not
  Claude's request input (which leaves the output out), and the ring reaches its end where OpenCode compacts.
  The steps of a compaction's own summary call (its message `summary`) are counted as usage but are no context:
  that call reads the whole context it compacts. A `compaction` part leaves the context unknown until the next
  step; an automatic one (`auto`, not after a provider's overflow error: `overflow`) is observed at the last
  context before it, for that model. Subagent sessions (children) are not read.

  The cursor is the last part's `time_created` (when it was first written: OpenCode sets it on insert and never
  on update) and its id, which orders parts written in one millisecond (OpenCode's ascending ids: 12 hex digits of
  ms * 4096 + a per-process counter, then random characters). Never the id alone: it keeps only the low 48 bits
  of that number, so it wraps every 2^36 ms (about 795 days; last on 2026-08-14), after which new ids sort below
  old ones (OpenCode 1.18.30, its `Identifier.ascending`). A part written into the past (its time behind the
  cursor: a clock stepped back) is never read: an undercount only, never a count twice.

  Its parts can be read again into the state it kept (migration 057 put the cursor back to the start, to keep
  each response's cost): that changes nothing kept. A response is its part's id (stored once); a peak is a
  largest value; a compaction replaces the one kept only when it is later, and what follows one counts only after
  it, so the observed point stays as it was throughout, never falling back meanwhile.

A reader keeps what it needs to go on after a restart in `state` (JSON), stored with the file's offset (or, for a
store, its cursor)."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from muxtower.sources.opencode.store_db import UsageBatch, UsagePart


@dataclass
class Response:
    id: str  # the same response, however often its log repeats it
    at: datetime
    model: str | None
    input: int  # uncached input
    cache_read: int
    cache_write: int
    output: int
    cost: float | None = None  # what the agent itself recorded for it (USD), where its reader `records_cost`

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


@dataclass
class InUse:
    """The model an agent's log last says it works with."""

    model: str  # "": an effort chosen before the log named a model
    effort: str | None
    at: datetime
    effort_at: datetime | None = None  # the effort was chosen on its own, then: later than the model was named

    def state(self) -> dict[str, Any]:
        kept = {"model": self.model, "effort": self.effort, "at": self.at.isoformat()}
        return {**kept, "effort_at": self.effort_at.isoformat()} if self.effort_at else kept


def _in_use(model: object, effort: object, at: datetime) -> InUse | None:
    if not isinstance(model, str) or not model:
        return None
    return InUse(model, effort if isinstance(effort, str) and effort else None, at)


def _in_use_kept(said: dict[str, Any]) -> InUse | None:
    kept = said.get("in_use")
    if not isinstance(kept, dict):
        return None
    if (chosen := kept.get("effort_at")) and isinstance(kept.get("model"), str):
        return InUse(kept["model"], kept.get("effort"), _when(kept.get("at")), _when(chosen))
    return _in_use(kept.get("model"), kept.get("effort"), _when(kept.get("at")))


NAMED_EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")


def split_effort(model: str) -> tuple[str, str | None]:
    """A model's name that ends in its effort ("gemini-4-carbon-high"), as the two."""
    name, _, last = model.rpartition("-")
    return (name, last) if name and last in NAMED_EFFORTS else (model, None)


COMMAND_SAID = "<local-command-stdout>"
CHOSE_MODEL = re.compile(r"Set model to `([^`(]+?)(?: \(([^`)]*)\))?`")
WITH_EFFORT = re.compile(r"\bwith `?([a-z]+)`? effort\b")
CHOSE_EFFORT = re.compile(r"(?:Set effort level|Effort level set|Effort set) to `?([a-z]+)")
BOLD = re.compile(r"(?:\x1b\[[0-9;]*m)+")


def _claude_chose(said: str, using: InUse | None, at: datetime) -> InUse | None:
    """What a /model or an /effort in Claude Code leaves in use, by its answer; None: it changed neither. Another
    model's effort is not known unless the answer says it."""
    said = BOLD.sub("`", said.removeprefix(COMMAND_SAID))
    if match := CHOSE_MODEL.match(said):
        name, note = match.groups()
        effort = WITH_EFFORT.search(said, match.end())
        return _in_use(note if note and note.startswith("claude-") else name, effort and effort[1], at)
    if match := CHOSE_EFFORT.match(said):
        level = match[1] if match[1] in NAMED_EFFORTS else None
        return InUse(using.model if using else "", level, using.at if using else at, at)
    return None


class UsageReader(Protocol):
    source: str  # "lines": an append-only log, read by offset; "store": an agent's database, by a cursor
    records_cost: bool  # its responses carry the agent's own cost (`Response.cost`), shown before the estimate
    subagents_counted: bool
    # A response's request input is a context of the session's (its largest is the session's peak, read from the
    # store); else the reader keeps its own peaks (`peaks`), by its own measure.
    contexts_in_responses: bool
    effort_in_model: bool  # its models' names end in their effort (`split_effort`)

    def in_use(self) -> InUse | None: ...  # kept in its state's `in_use` (null: its log names no model yet)
    def reading(self) -> Reading | None: ...
    def observed(self) -> dict[str, tuple[int, datetime]]: ...  # model → the context its last auto compaction was at
    def peaks(self) -> dict[str, int]: ...  # model → its largest context, where the reader keeps them
    def cache_ttl(self) -> int | None: ...  # seconds its prompt cache lives after a request, where its log says
    def fresh(self) -> tuple[int, datetime] | None: ...  # the context of the first response after a compaction
    def state(self) -> dict[str, Any]: ...


class LineReader(UsageReader, Protocol):
    def feed(self, line: bytes) -> Response | None: ...


class StoreReader(UsageReader, Protocol):
    def fetch(self, locator: str, limit: int, count: bool) -> "UsageBatch": ...  # blocking; Unavailable
    def feed_part(self, part: "UsagePart") -> Response | None: ...
    def passed(self, cursor: tuple[int, str] | None) -> None: ...  # read past `cursor`

    @staticmethod
    def file_of(locator: str) -> str: ...  # the store's file

    @staticmethod
    def thread_of(locator: str) -> str: ...  # the conversation a locator names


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


TTL_FIELDS = (("ephemeral_5m_input_tokens", 300), ("ephemeral_1h_input_tokens", 3600))  # shortest first


def _ttl_of(written: object) -> int | None:
    """How long what a response wrote to the cache is kept (Claude's `usage.cache_creation`): the shortest of
    what it wrote, since the prefix's end, written last, goes first. None: it wrote nothing, or does not say."""
    if not isinstance(written, dict):
        return None
    return next((seconds for key, seconds in TTL_FIELDS if _int(written.get(key))), None)


def _json(line: bytes) -> dict[str, Any] | None:
    try:
        payload = json.loads(line)
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


class ClaudeTranscriptReader:
    source = "lines"
    records_cost = False  # none: its cost is the estimate at the TOML's prices
    subagents_counted = False
    contexts_in_responses = True  # a response's input is its request's context: the largest is the session's
    effort_in_model = False
    # A line that names neither is not parsed: most of a transcript is tool results, never read for usage.
    WANTED = (b'"usage"', b"compact_boundary", b"<local-command-stdout>Set ", b"<local-command-stdout>Effort ")

    def __init__(self, state: dict[str, Any] | None = None) -> None:
        said = state or {}
        self._reading: Reading | None = None
        self._in_use = _in_use_kept(said)
        if isinstance(said.get("tokens"), int) or said.get("at"):
            self._reading = Reading(said.get("tokens"), _when(said.get("at")), said.get("model"))
        self._compactions = _compactions(said.get("observed"), self._reading)
        pending = said.get("pending")  # an automatic compaction before any response: its model is the next one's
        self._pending = (
            Compaction(_int(pending.get("tokens")), _when(pending.get("at")))
            if isinstance(pending, dict) and _int(pending.get("tokens"))
            else None
        )
        self._ttl = _int(said.get("ttl")) or None
        fresh = said.get("fresh")
        self._fresh = (
            (_int(fresh.get("tokens")), _when(fresh.get("at")))
            if isinstance(fresh, dict) and _int(fresh.get("tokens"))
            else None
        )
        self._compacted_since = said.get("compacted_since") is True  # a compaction, no response after it yet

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
        if not isinstance(message, dict):
            return None
        said = message.get("content")
        if payload.get("type") == "user" and isinstance(said, str) and said.startswith(COMMAND_SAID):
            self._in_use = _claude_chose(said, self._in_use, _when(payload.get("timestamp"))) or self._in_use
        if payload.get("type") != "assistant":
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
        self._in_use = _in_use(response.model, payload.get("effort"), response.at) or self._in_use
        if (ttl := _ttl_of(usage.get("cache_creation"))) is not None:
            self._ttl = ttl
        if self._compacted_since:
            self._fresh, self._compacted_since = (response.request_input, response.at), False
        if response.model:
            if self._pending is not None:
                self._compactions[response.model], self._pending = self._pending, None
            if (seen := self._compactions.get(response.model)) is not None:
                seen.after = max(seen.after, response.request_input)
        return response

    def _compacted(self, payload: dict[str, Any]) -> None:
        at, model = _when(payload.get("timestamp")), self._reading.model if self._reading else None
        self._reading = Reading(None, at, model)
        self._compacted_since = True  # by hand or on its own: the next response starts from the summary
        meta = payload.get("compactMetadata")
        if not isinstance(meta, dict) or meta.get("trigger") != "auto" or meta.get("precomputed") is True:
            return
        if not (tokens := _int(meta.get("preTokens", meta.get("pre_tokens")))):
            return
        if model:
            self._compactions[model] = Compaction(tokens, at)
        else:
            self._pending = Compaction(tokens, at)

    def in_use(self) -> InUse | None:
        return self._in_use

    def reading(self) -> Reading | None:
        return self._reading

    def observed(self) -> dict[str, tuple[int, datetime]]:
        return {m: (c.tokens, c.at) for m, c in self._compactions.items() if c.after <= c.tokens}

    def peaks(self) -> dict[str, int]:
        return {}  # its responses' inputs are its contexts: the store's

    def cache_ttl(self) -> int | None:
        return self._ttl

    def fresh(self) -> tuple[int, datetime] | None:
        return self._fresh

    def state(self) -> dict[str, Any]:
        r = self._reading
        found: dict[str, Any] = {"tokens": r.tokens, "at": r.at.isoformat(), "model": r.model} if r else {}
        if self._ttl:
            found["ttl"] = self._ttl
        if self._fresh is not None:
            found["fresh"] = {"tokens": self._fresh[0], "at": self._fresh[1].isoformat()}
        if self._compacted_since:
            found["compacted_since"] = True
        if self._compactions:
            found["observed"] = {
                m: {"tokens": c.tokens, "at": c.at.isoformat(), "after": c.after} for m, c in self._compactions.items()
            }
        if self._pending is not None:
            found["pending"] = {"tokens": self._pending.tokens, "at": self._pending.at.isoformat()}
        return found


class AgyTranscriptReader:
    """One model step per public row. The input excludes cache hits. Checkpoints repeat usage."""

    source = "lines"
    records_cost = False
    contexts_in_responses = True
    subagents_counted = False
    effort_in_model = True

    def __init__(self, state: dict[str, Any] | None = None) -> None:
        said = state or {}
        self._reading: Reading | None = None
        self._in_use = _in_use_kept(said)
        if said.get("at"):
            self._reading = Reading(said.get("tokens"), _when(said["at"]), said.get("model"))
        self._compactions = _compactions(said.get("observed"), self._reading)
        fresh = said.get("fresh")
        self._fresh = (
            (_int(fresh.get("tokens")), _when(fresh.get("at")))
            if isinstance(fresh, dict) and _int(fresh.get("tokens"))
            else None
        )
        self._compacted_since = said.get("compacted_since") is True

    def feed(self, line: bytes) -> Response | None:
        if b'"input_tokens"' not in line and b'"CHECKPOINT"' not in line:
            return None
        row = _json(line)
        if not row:
            return None
        if row.get("type") == "CHECKPOINT":
            if row.get("source") == "SYSTEM" and row.get("status") == "DONE":
                self._compacted(row)
            return None
        if row.get("type") != "PLANNER_RESPONSE" or row.get("source") != "MODEL":
            return None
        step, stamp, model = row.get("step_index"), row.get("created_at"), row.get("model")
        counts = [row.get(key) for key in ("input_tokens", "cache_read_tokens", "output_tokens")]
        if any(type(n) is not int or not 0 <= n < 2**53 for n in [step, *counts]):
            return None
        if not isinstance(stamp, str) or not isinstance(model, str) or not model or len(model) > 256:
            return None
        try:
            at = datetime.fromisoformat(stamp)
        except ValueError:
            return None
        if at.tzinfo is None:
            return None
        inp, cached, out = map(_int, counts)
        context = inp + cached
        self._reading = Reading(context, at, model)
        self._in_use = _in_use(*split_effort(model), at)
        if self._compacted_since:
            self._fresh, self._compacted_since = (context, at), False
        if (seen := self._compactions.get(model)) is not None and at > seen.at:
            seen.after = max(seen.after, context)
        # A session can span multiple conversations, each numbering its own steps from zero.
        return Response(f"step:{stamp}:{step}", at, model, inp, cached, 0, out)

    def _compacted(self, row: dict[str, Any]) -> None:
        stamp = row.get("created_at")
        at = _when(stamp)
        last = self._reading
        model = last.model if last else None
        self._reading = Reading(None, at, model)
        self._compacted_since = True
        if last is not None and last.tokens and model:
            known = self._compactions.get(model)
            if known is None or at > known.at:
                self._compactions[model] = Compaction(last.tokens, at)

    def in_use(self) -> InUse | None:
        return self._in_use

    def reading(self) -> Reading | None:
        return self._reading

    def observed(self) -> dict[str, tuple[int, datetime]]:
        return {m: (c.tokens, c.at) for m, c in self._compactions.items() if c.after <= c.tokens}

    def peaks(self) -> dict[str, int]:
        return {}

    def cache_ttl(self) -> int | None:
        return None

    def fresh(self) -> tuple[int, datetime] | None:
        return self._fresh

    def state(self) -> dict[str, Any]:
        r = self._reading
        found: dict[str, Any] = {"tokens": r.tokens, "at": r.at.isoformat(), "model": r.model} if r else {}
        if self._fresh is not None:
            found["fresh"] = {"tokens": self._fresh[0], "at": self._fresh[1].isoformat()}
        if self._compacted_since:
            found["compacted_since"] = True
        if self._compactions:
            found["observed"] = {
                m: {"tokens": c.tokens, "at": c.at.isoformat(), "after": c.after} for m, c in self._compactions.items()
            }
        return found


TOTALS = ("input_tokens", "cached_input_tokens", "output_tokens")


class CodexRolloutReader:
    source = "lines"
    records_cost = False
    contexts_in_responses = False  # a response is a step between running totals, maybe of several requests
    subagents_counted = False
    effort_in_model = False
    # The only lines read: the rest is not parsed.
    WANTED = (b"token_count", b"turn_context", b"thread_settings_applied")

    def __init__(self, state: dict[str, Any] | None = None) -> None:
        said = state or {}
        last = said.get("totals")
        self._totals: dict[str, int] = {k: _int(last.get(k)) for k in TOTALS} if isinstance(last, dict) else {}
        self._model: str | None = said.get("model")
        self._reading: Reading | None = None
        self._in_use = _in_use_kept(said)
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
            self._in_use = _in_use(body["model"], body.get("effort"), _when(payload.get("timestamp"))) or self._in_use
            return None
        settings = body.get("thread_settings")
        if body.get("type") == "thread_settings_applied" and isinstance(settings, dict):
            at = _when(payload.get("timestamp"))
            self._in_use = _in_use(settings.get("model"), settings.get("reasoning_effort"), at) or self._in_use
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

    def in_use(self) -> InUse | None:
        return self._in_use

    def reading(self) -> Reading | None:
        return self._reading

    def observed(self) -> dict[str, tuple[int, datetime]]:
        return {}  # none read from its rollout

    def peaks(self) -> dict[str, int]:
        return {}  # none: a response may be several requests

    def cache_ttl(self) -> int | None:
        return None  # its rollout says what was read from a cache, never for how long it is kept

    def fresh(self) -> tuple[int, datetime] | None:
        return None

    def state(self) -> dict[str, Any]:
        found: dict[str, Any] = {"totals": self._totals, "model": self._model}
        if r := self._reading:
            found.update(tokens=r.tokens, at=r.at.isoformat(), window=r.window)
        return found


def _cost(value: object) -> float | None:
    """A cost OpenCode recorded: a positive finite number, else none. Its 0 is not a price: it writes 0 for a model
    it has no price for (a router, an unlisted model) and for one used through a subscription (its plugins zero the
    prices of a ChatGPT login's models, 1.18.30), as well as for a free one; a figure there is the estimate's."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 < value < 1e9:
        return None
    return float(value)


def _count(value: object) -> int:
    """A token count as OpenCode writes it (a JSON number, maybe written as a float): 0 when not one."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not value > 0 or value != value:
        return 0
    return int(value) if value < 2**53 else 0


class OpenCodeStoreReader:
    source = "store"
    records_cost = True  # each step's `cost`: OpenCode's own figure, at its catalogue's prices
    subagents_counted = False
    contexts_in_responses = False  # its contexts include the output, and a summary call is none: its own peaks
    effort_in_model = False

    def __init__(self, state: dict[str, Any] | None = None) -> None:
        said = state or {}
        after = said.get("after")
        self.after: tuple[int, str] = (0, "")
        if isinstance(after, list) and len(after) == 2 and isinstance(after[0], int) and isinstance(after[1], str):
            self.after = (after[0], after[1])
        self._reading: Reading | None = None
        self._in_use = _in_use_kept(said)
        if isinstance(said.get("tokens"), int) or said.get("at"):
            self._reading = Reading(said.get("tokens"), _when(said.get("at")), said.get("model"))
        self._compactions = _compactions(said.get("observed"), self._reading)
        peaks = said.get("peaks")
        self._peaks = {str(m): _int(v) for m, v in peaks.items() if _int(v)} if isinstance(peaks, dict) else {}

    @staticmethod
    def file_of(locator: str) -> str:
        from muxtower.sources.opencode.archive import SEPARATOR

        return locator.rpartition(SEPARATOR)[0]

    @staticmethod
    def thread_of(locator: str) -> str:
        from muxtower.sources.opencode.archive import SEPARATOR

        return locator.rpartition(SEPARATOR)[2]

    def fetch(self, locator: str, limit: int, count: bool) -> "UsageBatch":
        from pathlib import Path

        from muxtower.errors import Unavailable
        from muxtower.sources.opencode.store_db import read_usage

        db, session = self.file_of(locator), self.thread_of(locator)
        if not db or not session:
            raise Unavailable("not a locator of an OpenCode session")
        return read_usage(Path(db), session, self.after, limit, count)

    def passed(self, cursor: tuple[int, str] | None) -> None:
        if cursor is not None and cursor > self.after:
            self.after = cursor

    def feed_part(self, part: "UsagePart") -> Response | None:
        self.passed((part.time_created, part.id))
        data, at = part.data, datetime.fromtimestamp(part.time_created / 1000, UTC)
        if data.get("type") == "compaction":
            self._compacted(data, at)
            return None
        tokens = data.get("tokens")
        if data.get("type") != "step-finish" or not isinstance(tokens, dict):
            return None
        said_cache = tokens.get("cache")
        cache: dict[str, Any] = said_cache if isinstance(said_cache, dict) else {}
        provider, model_id = part.message.get("providerID"), part.message.get("modelID")
        model = model_id if isinstance(model_id, str) and model_id else None
        if model and isinstance(provider, str) and provider:
            model = f"{provider}/{model}"
        response = Response(
            id=part.id, at=at, model=model, input=_count(tokens.get("input")), cache_read=_count(cache.get("read")),
            cache_write=_count(cache.get("write")),
            output=_count(tokens.get("output")) + _count(tokens.get("reasoning")), cost=_cost(data.get("cost")),
        )  # fmt: skip
        if part.message.get("summary") is True:
            return response  # a compaction's summary call: usage, but it read the context it compacts
        context = response.request_input + response.output
        self._reading = Reading(context, at, model)
        variant = part.message.get("variant")
        self._in_use = _in_use(model, None if variant == "default" else variant, at) or self._in_use
        if model:
            self._peaks[model] = max(self._peaks.get(model, 0), context)
            if (seen := self._compactions.get(model)) is not None and at > seen.at:  # since it, never before
                seen.after = max(seen.after, context)
        return response

    def _compacted(self, data: dict[str, Any], at: datetime) -> None:
        last = self._reading
        self._reading = Reading(None, at, last.model if last else None)
        if data.get("auto") is not True or data.get("overflow") is True:
            return  # by hand, or after the provider refused a request too large: not where it compacts
        if last is None or not last.tokens or not last.model:
            return
        known = self._compactions.get(last.model)
        if known is None or at > known.at:  # its latest: one read again (or an older one) changes nothing kept
            self._compactions[last.model] = Compaction(last.tokens, at)

    def in_use(self) -> InUse | None:
        return self._in_use

    def reading(self) -> Reading | None:
        return self._reading

    def observed(self) -> dict[str, tuple[int, datetime]]:
        return {m: (c.tokens, c.at) for m, c in self._compactions.items() if c.after <= c.tokens}

    def peaks(self) -> dict[str, int]:
        return dict(self._peaks)

    def cache_ttl(self) -> int | None:
        return None  # its parts count cache reads and writes, never how long they are kept

    def fresh(self) -> tuple[int, datetime] | None:
        return None

    def state(self) -> dict[str, Any]:
        r = self._reading
        found: dict[str, Any] = {"after": list(self.after)}
        if r:
            found.update(tokens=r.tokens, at=r.at.isoformat(), model=r.model)
        if self._compactions:
            found["observed"] = {
                m: {"tokens": c.tokens, "at": c.at.isoformat(), "after": c.after} for m, c in self._compactions.items()
            }
        if self._peaks:
            found["peaks"] = self._peaks
        return found


USAGE_READERS: dict[str, Callable[[dict[str, Any] | None], UsageReader]] = {
    "agy-jsonl": AgyTranscriptReader,
    "claude-transcript": ClaudeTranscriptReader,
    "codex-rollout": CodexRolloutReader,
    "opencode-store": OpenCodeStoreReader,
}


def source_of(reader: str) -> str:
    """What a format of USAGE_READERS reads: "lines" (a log, by offset) or "store" (a database, by a cursor)."""
    return USAGE_READERS[reader](None).source
