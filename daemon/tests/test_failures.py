"""A turn that failed is the session's state until a later turn, whoever said so and whatever the screen shows since."""

import dataclasses
import json
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from muxtower.agents.codex.turns import error_code
from muxtower.app import create_app
from muxtower.config import load_settings
from muxtower.hooks.events import HookEvent, apply_event
from muxtower.hooks.linked import LinkedEvent, apply_linked
from muxtower.hooks.linked import LinkedKind as K
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import APPROVABLE_STATES
from muxtower.runtimes.models import AgentState as S
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.failures import (
    FailedTurn,
    TurnMark,
    after_event,
    after_linked,
    after_mark,
    after_screen,
    on_clock,
)
from muxtower.sessions.live import HookState, LiveSession, ScreenState, merge
from muxtower.sessions.models import Session
from muxtower.sessions.monitor import Monitor
from muxtower.sessions.transcript_cwd import TranscriptCwds
from muxtower.sources.codex.ports import Message
from muxtower.sources.codex.thread import Applied, CodexThread, apply, to_session
from muxtower.sources.remote_control.ports import RawEvent
from muxtower.sources.remote_control.service import RemoteControlSource
from tests import screens
from tests.fakes import FakeTmux
from tests.rc_fakes import FakeRemoteControl, session, user
from tests.test_linking import FakeProcesses
from tests.test_rc_turn_end import result, said

RUNTIMES = load_runtimes(None)
CODEX_ERROR = "› say hi\n\n■ Your access token could not be refreshed. Please sign in again.\n\n"
CODEX_BOX = "› draft\n\n  status"
CLAUDE_BOX = "─" * 40 + "\n❯ \n" + "─" * 40 + "\n  ? for shortcuts"


class Pane:
    """One session as the daemon keeps it: hooks, screens and the clock, in the order they come."""

    def __init__(self, runtime: str, monkeypatch: pytest.MonkeyPatch) -> None:
        self.runtime, self.live, self.now, self.linked = RUNTIMES[runtime], LiveSession(), 1000.0, False
        monkeypatch.setattr("time.monotonic", lambda: self.now)

    def hook(self, name: str, **fields: object) -> S:
        event = HookEvent(hook_event_name=name, **fields)  # type: ignore[arg-type]
        self.live.hook = apply_event(self.live.hook, event)
        self.live.failure = after_event(self.live.failure, event, self.runtime.errors, self.now)
        return self.state()

    def link(self, event: LinkedEvent) -> S:
        self.linked = True
        self.live.hook = apply_linked(self.live.hook, event)
        self.live.failure = after_linked(self.live.failure, event, self.runtime.errors, self.now)
        return self.state()

    def screen(self, text: str, later: float = 1.0) -> S:
        self.now += later
        found, before = self.runtime.classify(text), self.live.screen
        same = before is not None and before.classification.state == found.state
        self.live.screen = ScreenState(found, text, before.since if same and before else self.now)
        return self.state()

    def state(self) -> S:
        live, c = self.live, self.runtime.config
        if not self.linked:
            live.failure = after_screen(live.failure, live.hook, live.screen, self.runtime.errors, self.now)
        stale = c.busy_stale_seconds, c.busy_stale_hidden
        self.effective = merge(live.hook, live.screen, self.now, *stale, self.linked, live.failure)
        return self.effective.state


def test_an_error_on_the_screen_ends_a_stale_busy_and_outlasts_the_screen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pane = Pane("codex", monkeypatch)
    pane.hook("UserPromptSubmit")
    assert pane.screen("› say hi\n\n• Working (1s • esc to interrupt)\n\n" + CODEX_BOX) == S.BUSY
    assert pane.screen(CODEX_ERROR + CODEX_BOX, later=3) == S.ERROR
    assert pane.live.failure and pane.live.failure.kind == ErrorKind.LOGIN_REQUIRED
    assert pane.effective.pending and "sign in again" in (pane.effective.pending.detail or "")
    # A draft so tall that nothing of it is left on the screen, for an hour.
    for _ in range(3):
        assert pane.screen("  more\n" * 40 + "\n  status", later=1200) == S.ERROR
    assert pane.hook("UserPromptSubmit") == S.BUSY


def test_the_same_error_twice_in_a_row_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    pane = Pane("codex", monkeypatch)
    pane.hook("UserPromptSubmit")
    assert pane.screen(CODEX_ERROR + CODEX_BOX, later=3) == S.ERROR
    assert pane.hook("UserPromptSubmit") == S.BUSY
    assert pane.screen(CODEX_ERROR + CODEX_BOX, later=0.5) == S.BUSY  # maybe drawn before that prompt
    assert pane.screen(CODEX_ERROR + CODEX_ERROR + CODEX_BOX, later=2) == S.ERROR


def test_an_error_before_the_prompt_that_runs_now_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    pane = Pane("codex", monkeypatch)
    pane.hook("UserPromptSubmit")
    for later in (1, 5, 60):
        assert (
            pane.screen(CODEX_ERROR + "› again\n\n• Working (3s • esc to interrupt)\n\n" + CODEX_BOX, later) == S.BUSY
        )


@pytest.mark.parametrize(
    ("text", "code", "kind"),
    [
        ("You've hit your limit · resets 3pm", "rate_limit", ErrorKind.USAGE_LIMIT),
        ("API Error: Rate limit reached", "rate_limit", ErrorKind.RATE_LIMITED),
        ("Not logged in", "authentication_failed", ErrorKind.LOGIN_REQUIRED),
    ],
)
def test_a_failure_its_hook_told_of_stands_with_the_box_back_and_while_it_waits(
    monkeypatch: pytest.MonkeyPatch, text: str, code: str, kind: ErrorKind
) -> None:
    pane = Pane("claude-code", monkeypatch)
    pane.hook("UserPromptSubmit")
    assert pane.hook("StopFailure", error=code, last_assistant_message=text) == S.ERROR
    for _ in range(3):
        assert pane.screen(f"❯ hi\n\n● {text}\n\n{CLAUDE_BOX}", later=30) == S.ERROR
    assert pane.hook("Notification", notification_type="idle_prompt") == S.ERROR
    assert pane.hook("PostToolUse", tool_name="Read", agent_id="a1") == S.ERROR  # a subagent's
    assert pane.live.failure and pane.live.failure.kind == kind
    assert pane.effective.pending and pane.effective.pending.detail == text
    assert (pane.effective.pending.resets_at is not None) == ("resets" in text)


@pytest.mark.parametrize("ends", ["UserPromptSubmit", "PreToolUse", "Stop", "SessionStart", "Interrupt"])
def test_a_later_turn_or_conversation_ends_it(monkeypatch: pytest.MonkeyPatch, ends: str) -> None:
    pane = Pane("claude-code", monkeypatch)
    pane.hook("StopFailure", error="server_error")
    assert pane.hook(ends) != S.ERROR and pane.live.failure is None


def test_work_the_screen_shows_since_ends_it(monkeypatch: pytest.MonkeyPatch) -> None:
    pane = Pane("claude-code", monkeypatch)
    pane.hook("StopFailure", error="server_error")
    assert pane.screen(f"❯ hi\n\n✢ Misting… (2s · ↓ 1 tokens)\n\n{CLAUDE_BOX}") == S.BUSY
    assert pane.live.failure is None


def test_a_dialog_wins_over_it_and_it_is_back_once_the_dialog_is_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    pane = Pane("claude-code", monkeypatch)
    pane.hook("StopFailure", error="authentication_failed", last_assistant_message="Not logged in")
    assert pane.screen(screens.PERMISSION, later=5) == S.NEEDS_PERMISSION
    assert pane.screen(f"❯ hi\n\n{CLAUDE_BOX}", later=60) == S.ERROR


def test_a_linked_servers_idle_after_its_error_is_that_turns_end(monkeypatch: pytest.MonkeyPatch) -> None:
    pane = Pane("opencode", monkeypatch)
    pane.link(LinkedEvent(K.TURN_STARTED))
    assert pane.link(LinkedEvent(K.ERROR, error="APIError: it broke")) == S.ERROR
    assert pane.link(LinkedEvent(K.TURN_ENDED)) == S.ERROR
    assert pane.effective.pending and pane.effective.pending.detail == "APIError: it broke"
    assert pane.link(LinkedEvent(K.TURN_STARTED)) == S.BUSY
    assert pane.link(LinkedEvent(K.TURN_ENDED, last_message="Done.")) == S.IDLE


@pytest.mark.parametrize("runtime", list(RUNTIMES))
@pytest.mark.parametrize("asked", ["permission", "question", "plan"])
def test_a_hooks_prompt_stands_over_every_dialog_the_tests_know(
    monkeypatch: pytest.MonkeyPatch, runtime: str, asked: str
) -> None:
    """Whether the box shows comes from the layout now: it must not end a prompt that still waits."""
    prefix = {"claude-code": "", "antigravity": "AGY_"}.get(runtime, runtime.upper() + "_")
    others = ("CODEX_", "AGY_", "OPENCODE_")
    dialogs = {
        name: text
        for name, text in vars(screens).items()
        if isinstance(text, str)
        and name.isupper()
        and (name.startswith(prefix) if prefix else not name.startswith(others))
        and RUNTIMES[runtime].classify(text).state in APPROVABLE_STATES
    }
    assert dialogs
    state = {"permission": S.NEEDS_PERMISSION, "question": S.NEEDS_ANSWER, "plan": S.PLAN_REVIEW}[asked]
    for name, text in dialogs.items():
        pane = Pane(runtime, monkeypatch)
        pane.hook("Notification", notification_type="permission_prompt")
        assert pane.live.hook
        pane.live.hook.state = state
        for later in (1, 9, 30, 300):
            assert pane.screen(text, later) in APPROVABLE_STATES, (name, later)


# --- a transcript's own record of it ----------------------------------------------------------


def rollout(sub: str, at: float, **payload: object) -> str:
    stamp = datetime.fromtimestamp(at, UTC).isoformat().replace("+00:00", "Z")
    return json.dumps({"timestamp": stamp, "type": "event_msg", "payload": {"type": sub, **payload}}) + "\n"


SPENT = {"message": "You've hit your usage limit.", "codex_error_info": "usage_limit_exceeded"}
DROPPED = {"message": "stream lost", "codex_error_info": {"response_stream_disconnected": {"http_status_code": None}}}


def test_a_rollouts_last_turn_mark_is_read_with_its_folder(tmp_path: Path) -> None:
    t = tmp_path / "rollout-x.jsonl"
    meta = json.dumps({"type": "session_meta", "payload": {"cwd": "/w"}}) + "\n"
    filler = json.dumps({"type": "response_item", "payload": {"type": "message", "pad": "y" * 1000}}) + "\n"
    t.write_text(
        meta + rollout("task_started", 1, turn_id="t1") + rollout("task_complete", 2, turn_id="t1", error=SPENT)
    )
    read = TranscriptCwds()
    assert read.latest(str(t), "codex-rollout") == "/w"
    mark = read.turn(str(t))
    assert mark == TurnMark(2.0, "t1", True, True, "You've hit your usage limit.", "usage_limit_exceeded")
    with t.open("a") as f:
        f.write(filler * 3)
    read.latest(str(t), "codex-rollout")
    assert read.turn(str(t)) == mark and read.reads == 2
    with t.open("a") as f:
        f.write(rollout("task_started", 3, turn_id="t2") + filler * 200)
    read.latest(str(t), "codex-rollout")
    assert read.turn(str(t)) == TurnMark(3.0, "t2")
    again = TranscriptCwds()  # after a restart: looked for further back
    again.latest(str(t), "codex-rollout")
    assert again.turn(str(t)) == TurnMark(3.0, "t2")
    with t.open("a") as f:
        f.write(rollout("task_complete", 4, turn_id="t2", error=DROPPED))
    read.latest(str(t), "codex-rollout")
    assert (found := read.turn(str(t))) and found.code == "response_stream_disconnected"


def test_a_transcript_whose_format_marks_no_turns_is_read_no_further_for_one(tmp_path: Path) -> None:
    t = tmp_path / "a.jsonl"
    t.write_text((json.dumps({"type": "user", "cwd": "/w", "pad": "y" * 1000}) + "\n") * 200)
    read = TranscriptCwds()
    assert read.latest(str(t), "claude-jsonl") == "/w" and read.turn(str(t)) is None


def test_a_failure_only_its_transcript_tells_of(monkeypatch: pytest.MonkeyPatch) -> None:
    """The error itself is off the screen: a small pane, or a tall draft."""
    pane = Pane("codex", monkeypatch)
    monkeypatch.setattr("time.time", lambda: 9000.0 + pane.now)
    errors = pane.runtime.errors

    def mark(found: TurnMark) -> S:
        pane.live.failure = after_mark(pane.live.failure, found, pane.live.hook, errors, pane.now)
        return pane.state()

    pane.hook("UserPromptSubmit")
    tall = "  more\n" * 60 + "\n  status"
    assert pane.screen(tall, later=5) == S.BUSY
    assert (
        mark(TurnMark(9000.0 + pane.now - 1, "t1", True, True, "You've hit your usage limit.", "usage_limit_exceeded"))
        == S.ERROR
    )
    assert pane.live.failure and pane.live.failure.kind == ErrorKind.USAGE_LIMIT
    pane.now += 5
    assert pane.hook("UserPromptSubmit") == S.BUSY
    # The failure before that prompt, read late: not of the turn that runs.
    assert mark(TurnMark(9000.0 + pane.now - 3, "t1", True, True, "x", "unauthorized")) == S.BUSY
    pane.now += 5
    assert mark(TurnMark(9000.0 + pane.now, "t2", True, True, "x", "unauthorized")) == S.ERROR
    pane.now += 5
    assert mark(TurnMark(9000.0 + pane.now, "t3")) != S.ERROR  # a later turn started


def test_the_agents_own_code_replaces_what_the_screen_said(monkeypatch: pytest.MonkeyPatch) -> None:
    pane = Pane("codex", monkeypatch)
    monkeypatch.setattr("time.time", lambda: 9000.0 + pane.now)
    pane.hook("UserPromptSubmit")
    pane.screen("› hi\n\n■ Something odd.\n\n" + CODEX_BOX, later=5)
    assert pane.live.failure and pane.live.failure.kind == ErrorKind.UNKNOWN
    mark = TurnMark(9000.0 + pane.now, "t1", True, True, "Something odd.", "unauthorized")
    pane.live.failure = after_mark(pane.live.failure, mark, pane.live.hook, pane.runtime.errors, pane.now)
    assert pane.state() == S.ERROR and pane.live.failure and pane.live.failure.kind == ErrorKind.LOGIN_REQUIRED


class Machine:
    """A daemon that watches one Codex pane and its rollout, and can start again."""

    def __init__(self, folder: Path) -> None:
        self.tmux = FakeTmux()
        self.pane = self.tmux.add_pane("default", "work", "codex", cwd="/w")
        self.pane.info = dataclasses.replace(self.pane.info, pid=4242)
        self.pane.screen = "› draft\n\n  status"  # no error in sight
        self.folder, self.rollout = folder, folder / "rollout-x.jsonl"
        self.start()

    def start(self, follows: bool = True) -> None:
        settings = load_settings(
            config_file=self.folder / "none.toml", env={},
            overrides={"state_dir": self.folder / "s", "config_dir": self.folder / "c", "serve_ui": False},
        )  # fmt: skip
        self.sessions = create_app(settings, tmux=self.tmux, run_loops=False).state.sessions
        self.monitor = Monitor(self.sessions, FakeProcesses({}, {4242: str(self.rollout)} if follows else {}))

    def writes(self, *lines: str) -> None:
        with self.rollout.open("a") as f:
            f.write("".join(lines))

    def tick(self) -> tuple[S, int]:
        """The session's state, and how many alerts."""
        alerts = len(self.monitor.tick().attention)
        return self.sessions.list()[0].state, alerts


def test_the_daemon_takes_a_rollouts_failure_and_the_turn_after_it(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    machine.writes(rollout("task_started", time.time() - 9, turn_id="t1"))
    assert machine.tick() == (S.IDLE, 0)
    machine.writes(rollout("task_complete", time.time(), error=SPENT))
    assert machine.tick() == (S.ERROR, 1)
    pending = machine.sessions.list()[0].pending
    assert pending and pending.detail == SPENT["message"]
    assert machine.tick() == (S.ERROR, 0)
    machine.writes(rollout("task_started", time.time(), turn_id="t2"))
    assert machine.tick() == (S.IDLE, 0)


def test_an_error_from_before_the_daemon_knew_the_session_shows_without_an_alert(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    machine.writes(rollout("task_complete", time.time() - 3600, error=SPENT))
    assert machine.tick() == (S.ERROR, 0)


def test_a_failure_is_kept_across_a_restart_until_its_transcript_says_a_turn_started(tmp_path: Path) -> None:
    machine = Machine(tmp_path)
    machine.tick()
    machine.writes(rollout("task_complete", time.time(), error=SPENT))
    machine.tick()
    machine.start(follows=False)  # nothing but what was kept tells of it
    assert machine.tick() == (S.ERROR, 0)
    record = machine.sessions.repo.list()[0]
    failure = machine.sessions.live_of(record.id).failure
    assert failure and (failure.kind, failure.text) == (ErrorKind.USAGE_LIMIT, SPENT["message"])
    machine.writes(rollout("task_started", time.time(), turn_id="t2"))  # while it was down
    machine.start()
    assert machine.tick() == (S.IDLE, 0)
    machine.start(follows=False)  # its end is kept too
    assert machine.tick() == (S.IDLE, 0)


def test_a_kept_failure_reads_back_as_it_was() -> None:
    resets = datetime(2026, 1, 5, 15, tzinfo=UTC)
    at = time.monotonic() - 60
    failure = FailedTurn(
        ErrorKind.RATE_LIMITED, at, "Slow down…", "rate_limit", resets, "link", on_clock(at), resets, "abc"
    )
    back = FailedTurn.load(failure.dump())
    assert back and back.at == pytest.approx(failure.at, abs=0.5)
    assert dataclasses.replace(back, at=failure.at) == failure
    for unreadable in ("", "[]", "{}", '{"kind": "from a newer one", "at": 1, "source": "hook"}'):
        assert FailedTurn.load(unreadable) is None


def test_a_turn_end_without_an_error_does_not_clear_an_error_only_the_screen_tells_of() -> None:
    now = time.monotonic()
    failure = FailedTurn(ErrorKind.UNKNOWN, now - 5, "Odd.", source="screen")
    ended, started = TurnMark(time.time(), "t1", ended=True), TurnMark(time.time(), "t2")
    assert after_mark(failure, ended, None, None, now) == failure
    assert after_mark(dataclasses.replace(failure, source="hook"), ended, None, None, now) is None
    assert after_mark(failure, started, None, None, now) is None


def test_a_failure_read_late_says_when_it_happened() -> None:
    now = time.monotonic()
    screen = ScreenState(RUNTIMES["codex"].classify("› hi\n\n■ Odd.\n\n" + CODEX_BOX), "", now - 90)
    failure = after_screen(None, None, screen, RUNTIMES["codex"].errors, now)
    assert failure and abs((datetime.now(UTC) - failure.since).total_seconds() - 90) < 5


# --- sources with no pane ---------------------------------------------------------------------


def api_error(seq: int, code: str, text: str, **fields: object) -> RawEvent:
    message = {"role": "assistant", "content": [{"type": "text", "text": text}]}
    return RawEvent(seq, None, "worker", {"type": "assistant", "error": code, "message": message, **fields})


def test_a_remote_control_turn_that_ended_on_an_api_error_failed(tmp_path: Path) -> None:
    port = FakeRemoteControl()
    port.sessions = [session("cse_1", worker_status="idle", last_event_at="2026-01-05T12:00:00Z")]
    limit = "You've hit your limit · resets 3pm"
    port.events = {"cse_1": [user(1, "hi"), api_error(2, "rate_limit", limit), result(3, error=True)]}
    source = RemoteControlSource(port, {})
    source.errors = RUNTIMES["claude-code"].errors

    def view(*events: RawEvent) -> Session:
        port.events["cse_1"] += events
        port.sessions[0]["last_event_at"] = f"2026-01-05T12:00:{len(port.events['cse_1']):02}Z"
        source.tick()
        return source.views()[0]

    found = view()
    assert found.state == S.ERROR and found.needs_attention and found.pending
    assert found.pending.detail == limit and found.pending.resets_at is not None
    helper = said(4)
    helper.payload["parent_tool_use_id"] = "tu_1"
    assert view(helper).state == S.ERROR  # a subagent's words
    assert view(user(5, "again")).state == S.IDLE
    # The error of a try that worked in the end, and a turn the owner stopped, are no failure.
    assert view(api_error(6, "server_error", "API Error: Overloaded"), said(7), result(8)).state == S.IDLE
    assert view(user(9, "more"), said(10), result(11, error=True)).state == S.IDLE


def test_an_app_server_thread_whose_turn_failed_says_so_until_the_next() -> None:
    thread = CodexThread(raw={"id": "t"})
    errors = RUNTIMES["codex"].errors

    def heard(method: str, **params: object) -> Applied:
        return apply(thread, Message(method=method, params={"threadId": "t", **params}))

    error = {"message": "Usage limit.", "codexErrorInfo": "usageLimitExceeded"}
    for info in ("usageLimitExceeded", {"responseTooManyFailedAttempts": {"httpStatusCode": 500}}):
        heard("turn/started", turn={"id": "1"})
        failed = {"id": "1", "status": "failed", "error": {**error, "codexErrorInfo": info}}
        ended = heard("turn/completed", turn=failed)
        found = to_session(thread, errors=errors)
        assert ended.attention and found.state == S.ERROR and found.pending and found.pending.detail == "Usage limit."
    heard("turn/started", turn={"id": "2"})
    assert to_session(thread, errors=errors).state == S.IDLE
    assert not heard("turn/completed", turn={"id": "2", "status": "interrupted"}).attention
    assert to_session(thread, errors=errors).state == S.IDLE
    thread.take({"id": "t"}, [{"id": "3", "status": "failed", "items": [], "error": error}])  # after a restart
    assert to_session(thread, errors=errors).state == S.ERROR


@pytest.mark.parametrize(
    ("info", "code"),
    [
        ("usageLimitExceeded", "usage_limit_exceeded"),
        ("usage_limit_exceeded", "usage_limit_exceeded"),
        ({"httpConnectionFailed": {"httpStatusCode": None}}, "http_connection_failed"),
        (None, None),
        ({}, None),
        (3, None),
    ],
)
def test_a_codex_error_code_reads_the_same_from_a_rollout_and_the_app_server(info: object, code: str | None) -> None:
    assert error_code(info) == code


def test_a_subagents_failure_is_not_the_main_turns() -> None:
    event = HookEvent.model_validate({"hook_event_name": "StopFailure", "error": "rate_limit", "agent_id": "a1"})
    busy = HookState(S.BUSY, at=1.0)
    assert after_event(None, event, None, 2.0) is None and apply_event(busy, event) is busy
    main = HookEvent.model_validate({"hook_event_name": "StopFailure", "error": "rate_limit"})
    failed = apply_event(busy, main)
    assert after_event(None, main, None, 2.0) is not None and failed is not None and failed.state == S.ERROR


def test_a_working_hook_is_not_stale_while_its_rollout_says_the_turn_runs(tmp_path: Path) -> None:
    """Its status row, cut at the edge of a narrow pane before its timer, says nothing."""
    machine = Machine(tmp_path)
    machine.pane.screen = "› say hi\n\n• Reviewing the whole…\n\n" + CODEX_BOX
    machine.writes(rollout("task_started", time.time(), turn_id="t1"))
    machine.tick()
    live = machine.sessions.live_of(machine.sessions.list()[0].id)

    def long_after() -> S:
        live.hook = HookState(S.BUSY, at=time.monotonic() - 9999)
        assert live.screen is not None
        live.screen.since = time.monotonic() - 9999
        machine.tick()
        return machine.tick()[0]

    assert long_after() == S.BUSY and live.turn_runs
    machine.writes(rollout("turn_aborted", time.time(), turn_id="t1"))
    assert long_after() == S.IDLE and not live.turn_runs
    machine.writes(rollout("task_started", time.time(), turn_id="t2"))
    assert long_after() == S.BUSY
    other = tmp_path / "rollout-other.jsonl"  # it goes on in another file, which tells of no turn
    other.write_text(rollout("session_meta", time.time()))
    machine.monitor.processes = FakeProcesses({}, {4242: str(other)})
    assert long_after() == S.IDLE and not live.turn_runs
