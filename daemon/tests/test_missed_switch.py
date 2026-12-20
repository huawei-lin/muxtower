"""A thread switch whose SessionStart the daemon missed, or lost across a restart, recovers on current evidence."""

import json
from collections.abc import Callable
from unittest.mock import Mock

import pytest
from fastapi import FastAPI

from tests import screens, test_pane_threads
from tests.test_pane_threads import OTHER, SIDE, THREAD, Pane

pane = test_pane_threads.pane
NEWER = "01a17a60-0000-7000-8000-000000000003"
NEWER_COMPLETE = "01a17a60-0000-7000-8000-000000000004"


def restarted_on_old_root(p: Pane, make_app: Callable[..., FastAPI]) -> None:
    p.hook("SessionStart")
    p.hook("Stop", THREAD, last_assistant_message="old")
    p.capture(screens.CODEX_IDLE)
    p.start(make_app)  # /new or /resume happened while the daemon was down: its SessionStart is gone


def open_files(p: Pane, *threads: str) -> None:
    for fd in p.fds.iterdir():
        fd.unlink()
    for fd, thread in enumerate(threads, 3):
        (p.fds / str(fd)).symlink_to(p.path(thread))


def stays_on_new_root(p: Pane) -> None:
    s = p.sessions
    p.hook("Stop", THREAD, last_assistant_message="late")
    p.hook("Stop", SIDE, last_assistant_message="side")
    p.capture(screens.CODEX_IDLE)
    assert s.live_of(p.sid).main_thread == s.record(p.sid).agent_id == OTHER
    assert s.transcript_of(p.sid) == str(p.path(OTHER))


def test_pending_start_survives_restart(pane: Pane, make_app: Callable[..., FastAPI]) -> None:
    p = pane
    p.hook("SessionStart")
    p.capture(screens.CODEX_IDLE)
    p.path(OTHER).write_text("")  # /new: its first record not flushed yet
    p.hook("SessionStart", OTHER)
    p.start(make_app)
    p.file(OTHER)
    p.hook("Stop", OTHER, last_assistant_message="current")
    assert p.sessions.get(p.sid).last_message == "current"
    open_files(p, OTHER)
    stays_on_new_root(p)


def test_pending_start_keeps_only_a_path_naming_its_thread_in_the_launch_home(pane: Pane) -> None:
    p = pane
    p.hook("SessionStart")
    for path in ("relative.jsonl", str(p.home.parent / f"rollout-x-{OTHER}.jsonl"), str(p.path(SIDE))):
        p.hook("SessionStart", OTHER, transcript_path=path)
        assert p.sessions.live_of(p.sid).pending_start is None
        assert not json.loads(p.sessions.repo.load_hook_state(p.sid)).get("pending_start")


@pytest.mark.parametrize("report", ["PermissionRequest", "Stop"])
def test_first_report_after_missed_start_is_applied(pane: Pane, make_app: Callable[..., FastAPI], report: str) -> None:
    p = pane
    restarted_on_old_root(p, make_app)
    open_files(p, OTHER)
    p.hook(report, OTHER, tool_name="Bash", last_assistant_message="current")
    s = p.sessions
    assert s.live_of(p.sid).main_thread == OTHER
    if report == "Stop":
        assert s.get(p.sid).last_message == "current"
    else:
        assert s.get(p.sid).pending and s.get(p.sid).last_message is None
    stays_on_new_root(p)


@pytest.mark.parametrize("evidence", ["both-open", "old-open", "none-open", "side-open", "incomplete-open"])
def test_ambiguous_evidence_keeps_the_old_root(pane: Pane, make_app: Callable[..., FastAPI], evidence: str) -> None:
    p = pane
    restarted_on_old_root(p, make_app)
    p.path(NEWER).write_text("")  # a root whose first record is not complete: open_threads leaves it out
    opened = {"both-open": [THREAD, OTHER], "old-open": [THREAD], "none-open": [], "side-open": [OTHER, SIDE]}
    open_files(p, *opened.get(evidence, [OTHER, NEWER] if evidence == "incomplete-open" else [OTHER]))
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    p.capture(screens.CODEX_IDLE)
    assert p.sessions.live_of(p.sid).main_thread == THREAD
    assert p.sessions.get(p.sid).last_message == "old"


def test_root_started_in_this_run_is_not_replaced_by_a_late_report(pane: Pane) -> None:
    p = pane
    p.hook("SessionStart", OTHER)
    p.hook("SessionStart", source="resume")  # back to THREAD, seen live
    open_files(p, OTHER)  # a resumed rollout need not be open yet
    p.hook("Stop", OTHER, last_assistant_message="late")
    p.capture(screens.CODEX_IDLE)
    assert p.sessions.live_of(p.sid).main_thread == THREAD


def test_recovered_root_is_not_switched_back_by_the_old_one(pane: Pane, make_app: Callable[..., FastAPI]) -> None:
    p = pane
    restarted_on_old_root(p, make_app)
    open_files(p, OTHER)
    p.hook("UserPromptSubmit", OTHER)
    open_files(p, THREAD)
    p.hook("Stop", THREAD, last_assistant_message="late")
    assert p.sessions.live_of(p.sid).main_thread == OTHER
    assert p.sessions.get(p.sid).last_message is None


def test_late_report_of_a_former_root_after_restart_is_not_a_switch(
    pane: Pane, make_app: Callable[..., FastAPI]
) -> None:
    p = pane
    p.hook("SessionStart")
    p.capture(screens.CODEX_IDLE)
    p.hook("SessionStart", OTHER)
    p.hook("UserPromptSubmit", OTHER)
    p.capture(screens.CODEX_WORKING)
    open_files(p, THREAD)  # the previous root stays open, the current one is not
    p.start(make_app)
    p.hook("Stop", THREAD, last_assistant_message="late")
    live = p.sessions.live_of(p.sid)
    assert live.main_thread == OTHER and p.sessions.get(p.sid).last_message is None
    p.hook("SessionStart", THREAD, source="resume")  # an explicit return still switches
    assert live.main_thread == THREAD


@pytest.mark.parametrize("latched", [False, True])
def test_recovered_root_supersedes_a_saved_pending_start(
    pane: Pane, make_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch, latched: bool
) -> None:
    p = pane
    p.hook("SessionStart")
    p.capture(screens.CODEX_IDLE)
    if latched:
        p.hook("SessionStart", SIDE)
    p.path(NEWER).write_text("")  # /new to NEWER: its first record not flushed yet
    p.hook("SessionStart", NEWER)
    p.hook("Stop", THREAD, last_assistant_message="old")  # an ordinary report keeps the pending proof
    assert p.sessions.live_of(p.sid).pending_start == (NEWER, str(p.path(NEWER)))
    p.start(make_app)  # /new to OTHER while the daemon was down
    open_files(p, OTHER)
    p.hook("Stop", OTHER, last_assistant_message="current")
    s = p.sessions
    assert s.live_of(p.sid).main_thread == OTHER and s.live_of(p.sid).pending_start is None
    assert not json.loads(s.repo.load_hook_state(p.sid)).get("pending_start")
    p.capture(screens.CODEX_IDLE)
    p.file(NEWER)
    for restart in (False, True):
        if restart:
            p.start(make_app)
            open_files(p, OTHER)
        submitted = Mock()
        monkeypatch.setattr(p.sessions, "prompt_submitted", submitted)
        s = p.sessions
        p.hook("UserPromptSubmit", NEWER)
        p.hook("Stop", NEWER, last_assistant_message="late")
        assert s.live_of(p.sid).main_thread == OTHER
        assert s.get(p.sid).last_message == "current" and not submitted.called
        assert s.live_of(p.sid).multiple_threads is latched


def test_late_old_report_first_does_not_lock_out_the_new_root(pane: Pane, make_app: Callable[..., FastAPI]) -> None:
    p = pane
    restarted_on_old_root(p, make_app)
    p.hook("Stop", THREAD, last_assistant_message="late")  # the old root's last report, after the restart
    open_files(p, OTHER)
    p.hook("Stop", OTHER, last_assistant_message="current")
    assert p.sessions.live_of(p.sid).main_thread == OTHER
    assert p.sessions.get(p.sid).last_message == "current"
    stays_on_new_root(p)


def test_start_missed_while_up_recovers_without_a_restart(pane: Pane) -> None:
    p = pane
    p.hook("SessionStart")
    p.hook("Stop", THREAD, last_assistant_message="old")
    p.capture(screens.CODEX_IDLE)
    open_files(p, OTHER)  # its SessionStart timed out
    p.hook("PermissionRequest", OTHER, tool_name="Bash")
    assert p.sessions.live_of(p.sid).main_thread == OTHER and p.sessions.get(p.sid).pending
    stays_on_new_root(p)


def test_former_root_is_known_before_any_capture(pane: Pane) -> None:
    p = pane
    p.hook("SessionStart")
    p.hook("SessionStart", OTHER)
    open_files(p, THREAD)  # the new root not open yet, the old one still is
    p.hook("Stop", THREAD, last_assistant_message="late")
    assert p.sessions.live_of(p.sid).main_thread == OTHER
    assert p.sessions.get(p.sid).last_message is None


@pytest.mark.parametrize("between", ["start", "start-and-back"])
def test_a_switch_between_the_open_file_check_and_the_lock_voids_it(
    pane: Pane, monkeypatch: pytest.MonkeyPatch, between: str
) -> None:
    p = pane
    p.hook("SessionStart")
    p.capture(screens.CODEX_IDLE)
    open_files(p, OTHER)
    check = p.sessions.only_open

    def racing(record: object, thread: str) -> bool:
        found = check(record, thread)
        p.hook("SessionStart", NEWER_COMPLETE)
        if between == "start-and-back":
            p.hook("SessionStart", source="resume")
        return found

    p.file(NEWER_COMPLETE)
    monkeypatch.setattr(p.sessions, "only_open", racing)
    p.hook("Stop", OTHER, last_assistant_message="unverified")
    expected = THREAD if between == "start-and-back" else NEWER_COMPLETE
    assert p.sessions.live_of(p.sid).main_thread == expected
    assert p.sessions.get(p.sid).last_message is None
