"""A turn Remote Control's log says ended (`result`) ends a bridged session's "working" from its hooks alone (no Stop
came), and one that ended with no reply to the owner's message is shown with that message, for Retry."""

import dataclasses
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from muxtower.app import create_app
from muxtower.claude_conversation import ConversationBuilder
from muxtower.config import load_settings
from muxtower.runtimes.models import AgentState
from muxtower.sessions.live import HookState
from muxtower.sessions.models import UnansweredPrompt
from muxtower.sessions.monitor import Monitor
from muxtower.sessions.turn_end import TurnEnd, turn_end
from muxtower.sources.remote_control.ports import RawEvent
from muxtower.sources.remote_control.service import RemoteControlSource
from tests import screens
from tests.fakes import FakeTmux
from tests.rc_fakes import FakeRemoteControl, assistant, session, tool_result, user
from tests.test_linking import FakeProcesses

ASKED = "What does this screenshot show?"


def result(seq: int, error: bool = False) -> RawEvent:
    payload = {"type": "result", "subtype": "error_during_execution" if error else "success", "is_error": error}
    return RawEvent(seq, "2026-10-18T10:00:04Z", "worker", payload)


def ended(*events: RawEvent) -> TurnEnd | None:
    builder = ConversationBuilder()
    builder.feed(list(events))
    assert builder.turn_end == turn_end(builder.items, builder._images, builder._local)
    return builder.turn_end


def said(seq: int, text: str = "It shows a login form.") -> RawEvent:
    return assistant(seq, {"type": "text", "text": text})


def ran(seq: int) -> RawEvent:
    return assistant(seq, {"type": "tool_use", "id": "tu_1", "name": "Bash", "input": {"command": "ls"}})


NO_REPLY = TurnEnd(UnansweredPrompt(text=ASKED))


def test_a_turn_that_ended_with_no_reply_to_the_message_is_unanswered() -> None:
    assert ended(user(1, ASKED), result(2)) == NO_REPLY  # the owner's case: nothing at all, then a done result
    assert ended(user(1, ASKED), ran(2), tool_result(3, "tu_1"), result(4, error=True)) == NO_REPLY  # failed, no text
    assert ended(user(1, ASKED, source="worker"), result(2, error=True)) == NO_REPLY  # typed in its terminal


def test_an_unanswered_message_says_how_many_pictures_retry_leaves_out() -> None:
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}
    content = [image, image, {"type": "text", "text": ASKED}]
    sent = RawEvent(1, None, "client", {"type": "user", "uuid": "u1", "message": {"role": "user", "content": content}})
    found = ended(sent, result(2))
    assert found is not None and found.unanswered == UnansweredPrompt(text=ASKED, images=2)
    assert ended(user(1, ASKED), result(2)) == TurnEnd(UnansweredPrompt(text=ASKED, images=0))


def test_how_the_turn_ended_is_read_again_only_after_new_events(monkeypatch: Any) -> None:
    import muxtower.claude_conversation as conversation

    reads: list[int] = []
    real = conversation.turn_end
    monkeypatch.setattr(
        conversation, "turn_end", lambda items, images, local: reads.append(len(items)) or real(items, images, local)
    )
    builder = ConversationBuilder()
    builder.feed([user(1, ASKED), result(2)])
    for _ in range(3):
        assert builder.turn_end == NO_REPLY
    builder.feed([user(1, ASKED)])  # a duplicate: nothing new
    assert builder.turn_end == NO_REPLY and len(reads) == 1
    builder.feed([said(3)])
    assert builder.turn_end is None and len(reads) == 2


def test_a_turn_that_answered_or_did_its_work_ended_as_any() -> None:
    assert ended(user(1, ASKED), said(2), result(3)) == TurnEnd()
    assert ended(user(1, ASKED), said(2), result(3, error=True)) == TurnEnd()  # it said something first
    assert ended(user(1, ASKED), ran(2), tool_result(3, "tu_1"), result(4)) == TurnEnd()  # work, no words needed
    assert ended(said(1), result(2)) == TurnEnd()  # a turn no message started (a background task's)


def test_no_turn_end_while_a_turn_may_be_under_way() -> None:
    assert ended(user(1, ASKED)) is None
    assert ended(user(1, ASKED), said(2)) is None
    assert ended(user(1, "first"), said(2), result(3), user(4, ASKED)) is None  # a new message since
    # A message queued during a turn, which ended before taking it in: "No reply" until it goes in, then gone.
    assert ended(user(1, "first"), user(2, ASKED), result(3)) == NO_REPLY
    assert ended(user(1, "first"), user(2, ASKED), result(3), said(4)) is None


def bridged(tmp_path: Path, events: list[RawEvent]) -> tuple[Any, TestClient, dict[str, str], RemoteControlSource]:
    tmux = FakeTmux()
    pane = tmux.add_pane("default", "work", "claude")
    pane.info = dataclasses.replace(pane.info, pid=4242)
    pane.screen = screens.IDLE_BOX  # the previous turn's end: the message came over Remote Control, not typed here
    port = FakeRemoteControl()
    port.sessions = [session("cse_1", worker_status="idle")]
    port.events = {"cse_1": events}
    source = RemoteControlSource(port, {})
    source.tick()
    settings = load_settings(
        config_file=tmp_path / "none.toml", env={},
        overrides={"state_dir": tmp_path / "s", "config_dir": tmp_path / "c", "serve_ui": False},
    )  # fmt: skip
    app = create_app(settings, tmux=tmux, run_loops=False, remote_control=source)
    monitor = Monitor(app.state.sessions, FakeProcesses({4242: "cse_1"}))
    monitor.tick()
    svc = app.state.sessions
    record = next(r for r in svc.repo.list())
    live = svc.live_of(record.id)
    live.hook = HookState(AgentState.BUSY, at=time.monotonic())  # UserPromptSubmit; no Stop will come
    svc.refresh(record, live, AgentState.IDLE)
    _, token = app.state.tokens.create("phone")
    return app, TestClient(app), {"Authorization": f"Bearer {token}"}, source


def listed(client: TestClient, auth: dict[str, str]) -> dict[str, Any]:
    return next(s for s in client.get("/v1/sessions", headers=auth).json() if s["remote_id"] == "cse_1")


def test_a_bridged_session_busy_by_its_hook_is_idle_once_the_log_ends_the_turn(tmp_path: Path) -> None:
    app, client, auth, _ = bridged(tmp_path, [user(1, ASKED)])
    assert listed(client, auth)["state"] == "busy"  # the message went in: working, by the hook
    port = FakeRemoteControl()
    port.sessions = [session("cse_1", worker_status="idle", last_event_at="2026-10-18T10:00:04Z")]
    port.events = {"cse_1": [user(1, ASKED), result(2)]}
    app.state.remote_control.port = port
    app.state.remote_control.tick()
    now = listed(client, auth)
    assert (now["state"], now["state_source"]) == ("idle", "remote")
    assert now["unanswered"]["text"] == ASKED
    alone = client.get(f"/v1/sessions/{now['id']}", headers=auth).json()
    assert alone["state"] == "idle" and alone["unanswered"]["text"] == ASKED


def test_a_normal_end_with_a_reply_is_idle_with_nothing_unanswered(tmp_path: Path) -> None:
    _, client, auth, _ = bridged(tmp_path, [user(1, ASKED), said(2), result(3)])
    now = listed(client, auth)
    assert (now["state"], now["unanswered"]) == ("idle", None)


def test_a_screen_at_work_is_believed_over_the_log(tmp_path: Path) -> None:
    """The log lags its polls: a turn the screen shows working is not ended by the previous turn's result."""
    app, client, auth, _ = bridged(tmp_path, [user(1, "first"), said(2), result(3)])
    tmux = app.state.sessions.tmux
    next(iter(tmux.panes.values())).screen = screens.BUSY_BOX
    Monitor(app.state.sessions, FakeProcesses({4242: "cse_1"})).tick()
    assert listed(client, auth)["state"] == "busy"


# Claude Code's own commands (`/compact`, `/clear`, `/model`) ask the model nothing: their turn ends with no reply by
# design, and is never "No reply". Shaped like what Claude Code writes: the command as typed (`<command-name>`), its
# output (`<local-command-stdout>`), a compaction's boundary and summary.


def command(seq: int, name: str, args: str = "", source: str = "worker") -> RawEvent:
    text = f"<command-name>{name}</command-name>\n<command-message>{name[1:]}</command-message>\n"
    return user(seq, text + f"<command-args>{args}</command-args>", source=source)


def stdout(seq: int, text: str = "") -> RawEvent:
    return user(seq, f"<local-command-stdout>{text}</local-command-stdout>", source="worker")


def boundary(seq: int, trigger: str = "manual") -> RawEvent:
    payload = {"type": "system", "subtype": "compact_boundary", "compact_metadata": {"trigger": trigger}}
    return RawEvent(seq, None, "worker", payload)


def summary(seq: int) -> RawEvent:
    event = user(seq, "This session is being continued from a previous conversation that ran out of context…", "worker")
    event.payload["isCompactSummary"] = True
    return event


BEFORE = [user(1, "Plan the launch"), said(2, "Here is the plan."), result(3)]


def test_a_compaction_typed_in_the_terminal_is_no_unanswered_message() -> None:
    compacted = ended(*BEFORE, boundary(4), summary(5), command(6, "/compact"), stdout(7, "Compacted"), result(8))
    assert compacted == TurnEnd()
    assert ended(*BEFORE, command(4, "/compact"), boundary(5), summary(6), result(7)) == TurnEnd()  # no output said


def test_a_compaction_sent_over_remote_control_is_no_unanswered_message() -> None:
    # The app sends the text; Claude Code runs it, and its log says the command again (the same message, not a second).
    sent = user(4, "/compact", source="client")
    after = [boundary(5), summary(6), command(7, "/compact"), stdout(8, "Compacted"), result(9)]
    assert ended(*BEFORE, sent, *after) == TurnEnd()
    assert ended(*BEFORE, user(4, "/compact"), result(5)) == TurnEnd()  # nothing at all after it


def test_a_clear_and_other_local_commands_are_no_unanswered_message() -> None:
    assert ended(command(1, "/clear"), stdout(2), result(3)) == TurnEnd()  # the new conversation's start
    assert ended(*BEFORE, command(4, "/clear"), result(5)) == TurnEnd()
    assert ended(*BEFORE, command(4, "/model", "opus"), stdout(5, "Set model to opus"), result(6)) == TurnEnd()
    assert ended(*BEFORE, user(4, "/status", source="client"), result(5, error=True)) == TurnEnd()
    bang = [user(4, "<bash-input>ls</bash-input>", "worker"), user(5, "<bash-stdout>a</bash-stdout><bash-stderr/>")]
    assert ended(*BEFORE, *bang, result(6)) == TurnEnd()  # a `!` line, run in its shell


def test_a_local_command_is_told_by_what_claude_code_wrote_of_it() -> None:
    # Its output as a system event (Claude Code 2.1: `/clear`'s and `/model`'s), after a message sent over RC.
    ran = {"type": "system", "subtype": "local_command", "content": "<local-command-stdout>Kept</local-command-stdout>"}
    assert ended(*BEFORE, user(4, "/model opus"), RawEvent(5, None, "worker", ran), result(6)) == TurnEnd()
    # Typed in the terminal, words with a slash are a message unless Claude Code wrote them as its command.
    typed = user(4, "/review the plan", source="worker")
    assert ended(*BEFORE, typed, result(5, error=True)) == TurnEnd(UnansweredPrompt(text="/review the plan"))
    # A turn that ended says nothing of what comes after: a later command's output leaves it unanswered.
    later = [RawEvent(6, None, "worker", ran)]
    assert ended(*BEFORE, user(4, ASKED), result(5, error=True), *later) == NO_REPLY


def test_a_command_that_expands_into_a_prompt_still_asks_for_a_reply() -> None:
    expanded = user(5, "# Check the build every five minutes", source="worker")
    expanded.payload["isSynthetic"] = True
    no_reply = ended(*BEFORE, command(4, "/loop", "5m check the build"), expanded, result(6, error=True))
    assert no_reply == TurnEnd(UnansweredPrompt(text="/loop 5m check the build"))


def test_a_message_with_no_reply_is_still_unanswered_around_compactions() -> None:
    assert ended(*BEFORE, user(4, ASKED), boundary(5, trigger="auto"), result(6, error=True)) == NO_REPLY
    # After a compaction: a real message that gets no reply is said so, with Retry.
    compacted = [boundary(4), summary(5), command(6, "/compact"), stdout(7), result(8)]
    assert ended(*BEFORE, *compacted, user(9, ASKED), result(10, error=True)) == NO_REPLY
    assert ended(*BEFORE, user(4, "/etc/hosts is empty, why?"), result(5)) == TurnEnd(
        UnansweredPrompt(text="/etc/hosts is empty, why?")
    )  # a path, not a command


def test_a_bridged_session_that_compacted_shows_no_unanswered_message(tmp_path: Path) -> None:
    """The owner's case: Claude Code in a tmux pane, also on Remote Control, compacted (typed in the pane, then sent
    from the app): idle, with nothing unanswered; a real message with no reply after it is unanswered."""
    log = [*BEFORE, boundary(4), summary(5), command(6, "/compact"), stdout(7, "Compacted"), result(8)]
    app, client, auth, _ = bridged(tmp_path, log)
    now = listed(client, auth)
    assert (now["state"], now["unanswered"]) == ("idle", None)
    port = FakeRemoteControl()
    port.sessions = [session("cse_1", worker_status="idle", last_event_at="2026-10-18T10:00:09Z")]
    port.events = {"cse_1": [*log, user(9, "/compact"), boundary(10), command(11, "/compact"), result(12)]}
    app.state.remote_control.port = port
    app.state.remote_control.tick()
    assert listed(client, auth)["unanswered"] is None
    port.events["cse_1"] += [user(13, ASKED), result(14, error=True)]
    port.sessions = [session("cse_1", worker_status="idle", last_event_at="2026-10-18T10:00:14Z")]
    app.state.remote_control.tick()
    assert listed(client, auth)["unanswered"]["text"] == ASKED
