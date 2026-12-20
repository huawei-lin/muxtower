"""Unanswered async follow-up questions read from an agent's transcript (e.g. Codex's
`request_user_input_async`, which queues questions in the TUI under "Queued follow-up inputs" without
printing the question text on screen).

Mirrors `transcript_cwd.py`: a transcript only grows, so each file is read once per `(inode, mtime_ns, size)`
version, starting from the end when first seen and reading only newly appended lines thereafter."""

import json
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from muxtower.runtimes.models import PendingQuestion, QuestionOption

FIRST_READS = (65_536, 1_048_576, 4_194_304)
TURN_ENDS = frozenset({"task_complete", "turn_complete", "turn_aborted", "task_aborted"})
QUESTION_REPLY_TAG = "<send_user_message_question_reply>"
ASYNC_TOOL_NAME = "request_user_input_async"


@dataclass(frozen=True)
class TranscriptQuestionBatch:
    """One or more pending async questions active in the current turn."""

    id: str
    questions: tuple[PendingQuestion, ...]


def _parse_options(raw: Any) -> list[QuestionOption]:
    if not isinstance(raw, list):
        return []
    out: list[QuestionOption] = []
    for item in raw:
        if isinstance(item, str):
            label = item.strip()
            if label:
                out.append(QuestionOption(label=label))
        elif isinstance(item, dict):
            label = str(item.get("label") or item.get("title") or "").strip()
            if not label:
                continue
            description = str(item.get("description") or "").strip() or None
            preview = str(item.get("preview") or "").rstrip() or None
            out.append(QuestionOption(label=label, description=description, preview=preview))
    return out


def _parse_questions(raw: Any) -> list[PendingQuestion]:
    if not isinstance(raw, list):
        return []
    out: list[PendingQuestion] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or item.get("question") or "").strip()
        if not title:
            continue
        header = str(item.get("header") or "").strip() or None
        multi = bool(item.get("multiSelect") or item.get("multi_select"))
        out.append(
            PendingQuestion(
                question=title,
                header=header,
                multi_select=multi,
                options=_parse_options(item.get("options")),
            )
        )
    return out


def _user_text(entry: dict[str, Any]) -> str:
    payload = entry.get("payload")
    if not isinstance(payload, dict):
        return ""
    if entry.get("type") == "event_msg":
        sub = payload.get("type")
        if sub == "user_message":
            return str(payload.get("message") or "")
        if sub == "item_completed":
            item = payload.get("item")
            if isinstance(item, dict) and item.get("type") == "UserMessage":
                content = item.get("content")
                if isinstance(content, list):
                    return "\n".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
                if isinstance(content, str):
                    return content
    return ""


def _extract_from_entry(entry: Any) -> tuple[str, list[PendingQuestion]] | None:
    """Returns `(call_id, questions)` when a transcript line introduces async follow-up questions."""
    if not isinstance(entry, dict):
        return None
    kind = entry.get("type")
    payload = entry.get("payload")
    if not isinstance(payload, dict):
        return None
    sub = payload.get("type")
    if kind == "event_msg" and sub == "item_completed":
        item = payload.get("item")
        if (
            isinstance(item, dict)
            and item.get("type") == "AgentMessage"
            and item.get("delivery") == "async"
            and item.get("questions")
        ):
            parsed = _parse_questions(item.get("questions"))
            if parsed:
                call_id = str(item.get("id") or f"async:{parsed[0].question[:40]}")
                return call_id, parsed
    if kind == "response_item" and sub == "function_call" and payload.get("name") == ASYNC_TOOL_NAME:
        raw_args = payload.get("arguments")
        if isinstance(raw_args, str):
            try:
                args = json.loads(raw_args)
            except ValueError:
                return None
        else:
            args = raw_args
        if isinstance(args, dict):
            parsed = _parse_questions(args.get("questions"))
            if parsed:
                call_id = str(payload.get("call_id") or payload.get("id") or f"async:{parsed[0].question[:40]}")
                return call_id, parsed
    return None


def _clears_async_questions(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    payload = entry.get("payload")
    if entry.get("type") == "event_msg" and isinstance(payload, dict) and payload.get("type") in TURN_ENDS:
        return True
    return QUESTION_REPLY_TAG in _user_text(entry)


def _apply_lines(
    active: dict[str, tuple[PendingQuestion, ...]], lines: list[bytes]
) -> dict[str, tuple[PendingQuestion, ...]]:
    current = dict(active)
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if _clears_async_questions(entry):
            current.clear()
            continue
        found = _extract_from_entry(entry)
        if found is not None:
            call_id, questions = found
            current[call_id] = tuple(questions)
    return current


def _to_batch(active: dict[str, tuple[PendingQuestion, ...]]) -> TranscriptQuestionBatch | None:
    if not active:
        return None
    flat = tuple(q for group in active.values() for q in group)
    if not flat:
        return None
    return TranscriptQuestionBatch(id=",".join(active.keys()), questions=flat)


@dataclass(frozen=True)
class _Read:
    stamp: tuple[int, int, int]
    upto: int
    active: dict[str, tuple[PendingQuestion, ...]]


class TranscriptQuestions:
    """Latest unanswered async questions per transcript, cached by file version."""

    def __init__(self) -> None:
        self._read: dict[str, _Read] = {}
        self._lock = threading.Lock()
        self.reads = 0

    def latest(self, transcript: str) -> TranscriptQuestionBatch | None:
        try:
            st = os.stat(transcript)
        except OSError:
            with self._lock:
                self._read.pop(transcript, None)
            return None
        stamp = (st.st_ino, st.st_mtime_ns, st.st_size)
        with self._lock:
            known = self._read.get(transcript)
        if known is not None and known.stamp == stamp:
            return _to_batch(known.active)
        if known is not None and known.stamp[0] == st.st_ino and known.upto <= st.st_size:
            read = self._appended(transcript, known, stamp)
        else:
            read = self._from_end(transcript, stamp)
        with self._lock:
            self._read[transcript] = read
        return _to_batch(read.active)

    def forget(self, keep: set[str]) -> None:
        with self._lock:
            self._read = {k: v for k, v in self._read.items() if k in keep}

    def _appended(self, transcript: str, known: _Read, stamp: tuple[int, int, int]) -> _Read:
        self.reads += 1
        try:
            with Path(transcript).open("rb") as f:
                f.seek(known.upto)
                data = f.read(stamp[2] - known.upto)
        except OSError:
            return known
        whole = data.rfind(b"\n") + 1
        active = _apply_lines(known.active, data[:whole].splitlines())
        return _Read(stamp, known.upto + whole, active)

    def _from_end(self, transcript: str, stamp: tuple[int, int, int]) -> _Read:
        self.reads += 1
        size, upto = stamp[2], 0
        try:
            with Path(transcript).open("rb") as f:
                for back in FIRST_READS:
                    start = max(0, size - back)
                    f.seek(start)
                    data = f.read(size - start)
                    whole = data.rfind(b"\n") + 1
                    upto = start + whole
                    lines = data[:whole].splitlines()
                    if start > 0 and lines:
                        lines = lines[1:]
                    active = _apply_lines({}, lines)
                    if active or start == 0 or any(_clears_async_questions(_safe_json(line)) for line in lines):
                        return _Read(stamp, upto, active)
        except OSError:
            return _Read(stamp, 0, {})
        return _Read(stamp, upto, {})


def _safe_json(line: bytes) -> Any:
    try:
        return json.loads(line)
    except ValueError:
        return None
