"""Turning agent tool calls and long text into the short lines a phone or glasses can show."""

import json
import re
from typing import Any

from muxtower.runtimes.models import PendingQuestion, QuestionOption

DETAIL_LIMIT = 4000
_PUA_DIRECTIVE = re.compile(r"\ue200([^\ue201\ue202]*)(?:\ue202([^\ue201]*))?\ue201")
_PUA_TRAILING = re.compile(r"\ue200[a-z][a-z0-9_]*(?:\ue202[^\ue201]*)?\Z")
_EXTRA_BLANKS = re.compile(r"[ \t]*\n(?:[ \t]*\n){2,}")


def strip_internal_markup(text: str) -> str:
    """Remove OpenAI/Codex internal PUA directives (`\\ue200tag\\ue202payload\\ue201`, such as
    `genui` widgets and `cite` markers), preserving human-readable `entity` labels."""
    if "\ue200" not in text:
        return text

    def _replace(match: re.Match[str]) -> str:
        tag, payload = match.group(1), match.group(2)
        if tag == "entity" and payload:
            try:
                parsed = json.loads(payload)
            except ValueError:
                parsed = None
            if isinstance(parsed, list) and len(parsed) >= 2 and isinstance(parsed[1], str):
                return parsed[1]
        return ""

    cleaned = _PUA_DIRECTIVE.sub(_replace, text)
    cleaned = _PUA_TRAILING.sub("", cleaned)
    cleaned = _EXTRA_BLANKS.sub("\n\n", cleaned)
    return cleaned.strip()


def truncate(text: str) -> str:
    return text if len(text) <= DETAIL_LIMIT else text[:DETAIL_LIMIT] + "…"


def tool_description(tool_input: Any) -> str | None:
    """What the agent said a tool call does, when it said (Claude Code's Bash and Task take one)."""
    value = tool_input.get("description") if isinstance(tool_input, dict) else None
    return (value.strip()[:200] or None) if isinstance(value, str) else None


def describe_tool_input(tool_input: Any) -> str | None:
    """The one thing a human needs to judge a tool call: the command, the path, the URL…"""
    if not isinstance(tool_input, dict):
        return None
    for key in ("command", "cmd", "file_path", "path", "url", "pattern", "query", "prompt", "plan"):
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            return truncate(value)
    questions = tool_input.get("questions")
    if isinstance(questions, list):
        texts = [q.get("question", "") for q in questions if isinstance(q, dict)]
        return truncate("\n".join(t for t in texts if t)) or None
    return truncate(json.dumps(tool_input, ensure_ascii=False, indent=1)) if tool_input else None


def questions_of(tool_input: Any) -> list[PendingQuestion]:
    """The questions of a multiple-choice prompt (AskUserQuestion's input), each with its options."""
    raw = tool_input.get("questions") if isinstance(tool_input, dict) else None
    found = []
    for q in raw if isinstance(raw, list) else []:
        options = [
            QuestionOption(
                label=str(o["label"]), description=str(o["description"]) if o.get("description") else None,
                preview=str(o["preview"]) if o.get("preview") else None,
            )
            for o in q.get("options") or [] if isinstance(o, dict) and o.get("label")
        ] if isinstance(q, dict) else []  # fmt: skip
        if options and q.get("question"):
            found.append(PendingQuestion(
                question=str(q["question"]), header=str(q["header"]) if q.get("header") else None,
                multi_select=bool(q.get("multiSelect")), options=options,
            ))  # fmt: skip
    return found
