"""Messages waiting in an agent's queue, sent in at once by the agent's own keys (`SendQueuedConfig`)."""

from muxtower.errors import Conflict
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Queue
from muxtower.sessions.ports import SessionRecord
from muxtower.sessions.service import SessionService

NO_QUEUE = "this agent has no way to send a queued message now"


def send_queued(sessions: SessionService, record: SessionRecord, state: AgentState) -> None:
    """Blocking. Presses the keys only while the agent works and its screen, read again now, shows a message
    waiting over an empty input box; else nothing is pressed."""
    runtime = sessions.runtime_of(record)
    said = runtime.config.send_queued if runtime else None
    if runtime is None or said is None:
        raise Conflict(NO_QUEUE)
    if state != AgentState.BUSY:
        raise Conflict("it is not working: nothing waits in its queue")
    queue = runtime.queue_of(sessions.tmux.capture(record.pane) or "")
    if queue is Queue.NONE:
        raise Conflict("no message is queued any more")
    if queue is Queue.DRAFT:
        raise Conflict("text is typed in its terminal's input box, and would be sent too")
    for step in said.keys:
        if step.key:
            sessions.tmux.send_key(record.pane, step.key)
        elif step.text:
            sessions.tmux.send_text(record.pane, step.text)
