"""What muxtower does on an OpenCode server for its pane (`sessions/linking.py`): answer a permission request or a
question, reject either, stop a turn, send a message. Each is asked of the server as it is now: a request is
looked up again before it is answered, and one gone is `Conflict` (answered where it runs), never a guess.

OpenCode's routes, from its `/doc` (1.18.30): `POST /permission/{id}/reply {reply: once|always|reject}`,
`POST /question/{id}/reply {answers: string[][]}`, `POST /question/{id}/reject`, `POST /session/{id}/abort`,
`POST /session/{id}/prompt_async {parts}` (204; no model or agent: the TUI's own choice stays)."""

from typing import Any

from muxtower.errors import Conflict, Invalid, NotFound
from muxtower.runtimes.models import Option
from muxtower.sources.opencode.ports import ServerPort
from muxtower.terminal.models import ImageInput

ONCE, ALWAYS, REJECT = "once", "always", "reject"
PERMISSION_OPTIONS = [
    Option(key=ONCE, label="Allow once"),
    Option(key=ALWAYS, label="Always allow"),
    Option(key=REJECT, label="Reject"),
]
ANSWERED_ELSEWHERE = "already answered where it runs"
SESSION_GONE = "its conversation is no longer on the agent's server (deleted there?)"


class OpenCodeActions:
    def permission_options(self) -> list[Option]:
        return list(PERMISSION_OPTIONS)

    def _pending(self, client: ServerPort, request_id: str) -> tuple[str, dict[str, Any]]:
        """("permission" | "question", the request) as the server lists it now; Conflict when it is gone."""
        for kind, path in (("permission", "/permission"), ("question", "/question")):
            for found in client.request("GET", path) or []:
                if isinstance(found, dict) and found.get("id") == request_id:
                    return kind, found
        raise Conflict(ANSWERED_ELSEWHERE)

    def approve(
        self, client: ServerPort, request_id: str, option: str | None, answers: list[list[str]] | None
    ) -> str | None:
        """Answers the request: a permission with `option` (once when none), a question with `answers`; the
        option answered (None for answers)."""
        kind, request = self._pending(client, request_id)
        if kind == "permission":
            if answers is not None:
                raise Invalid("a permission request takes an option, not answers")
            picked = option or ONCE
            if picked not in (ONCE, ALWAYS, REJECT):
                raise Invalid(f"no such option: {picked}")
            self._post(client, f"/permission/{request_id}/reply", {"reply": picked})
            return picked
        if answers is None:
            raise Invalid("a question takes answers")
        checked = _checked_answers(request, answers)
        self._post(client, f"/question/{request_id}/reply", {"answers": checked})
        return None

    def deny(self, client: ServerPort, request_id: str) -> None:
        kind, _ = self._pending(client, request_id)
        if kind == "permission":
            self._post(client, f"/permission/{request_id}/reply", {"reply": REJECT})
        else:
            self._post(client, f"/question/{request_id}/reject", None)

    def abort(self, client: ServerPort, session: str) -> None:
        self._post(client, f"/session/{session}/abort", None, gone=SESSION_GONE)

    def prompt(self, client: ServerPort, session: str, text: str, images: list[ImageInput] | None) -> None:
        parts: list[dict[str, Any]] = [{"type": "text", "text": text}]
        for n, image in enumerate(images or [], 1):
            extension = image.media_type.split("/", 1)[1]
            parts.append({
                "type": "file", "mime": image.media_type, "filename": f"image-{n}.{extension}",
                "url": f"data:{image.media_type};base64,{image.data}",
            })  # fmt: skip
        self._post(client, f"/session/{session}/prompt_async", {"parts": parts}, gone=SESSION_GONE)

    def _post(self, client: ServerPort, path: str, body: object, gone: str = ANSWERED_ELSEWHERE) -> None:
        """A 404 is Conflict(`gone`): a request answered (or ended) between the look and the answer; for a
        session's own calls, the session deleted."""
        try:
            client.request("POST", path, body)
        except NotFound:
            raise Conflict(gone) from None


def _checked_answers(request: dict[str, Any], answers: list[list[str]]) -> list[list[str]]:
    """One list of labels per question; a label it does not offer only where it takes free text (`custom`)."""
    questions = [q for q in request.get("questions") or [] if isinstance(q, dict)]
    if len(answers) != len(questions):
        raise Invalid(f"{len(questions)} question(s), {len(answers)} answer(s)")
    for question, picked in zip(questions, answers, strict=True):
        offered = {o.get("label") for o in question.get("options") or [] if isinstance(o, dict)}
        if not picked:
            raise Invalid("each question needs an answer")
        if len(picked) > 1 and not question.get("multiple"):
            raise Invalid("one answer only for that question")
        if question.get("custom") is False and any(label not in offered for label in picked):
            raise Invalid("an answer that is not one of its options")
    return answers
