"""Restarting replays only explicitly declared safe choices, including from older records."""

from datetime import UTC, datetime

import pytest

from muxtower.errors import Conflict
from muxtower.runtimes.spec import PermissionMode, builtin_spec
from muxtower.sessions.interrupted import launch_options, resume_args, stored_options
from muxtower.sessions.launch import mode_of
from muxtower.sessions.ports import SessionRecord, SessionSource
from muxtower.terminal.ports import PaneRef

CONFIG = builtin_spec("antigravity").model_copy(
    update={"processes": "agy", "option_values": ["--model", "--effort", "--mode", "--unsafe"]}
)
CID = "11111111-2222-4333-8444-555555555555"


@pytest.mark.parametrize(
    "flag",
    [
        "-i",
        "-ihello",
        "-r",
        "-r=old",
        "--conversation",
        "--resume",
        "--prompt-interactive=hello",
        "--mode",
        "--mode=auto",
        "--mode=accept-edits",
        "--dangerously-skip-permissions",
        "--unsafe",
        "--auto",
        "--",
        "hello",
        "--model=--auto",
        "--effort=two words",
    ],
)
def test_prompt_and_privilege_options_are_never_replayed(flag: str) -> None:
    safe = ["--mode", "plan", "--model", "small", "--effort=high"]
    args = [*safe, flag, "--model", "private"]
    assert launch_options(args, CONFIG) == safe
    record = example_record(args)
    assert resume_args(record, CONFIG) == [*safe, *CONFIG.resume, CID]
    assert record.launch_args == args
    record.agent_id = "--auto"
    with pytest.raises(Conflict):
        resume_args(record, CONFIG)


def example_record(args: list[str]) -> SessionRecord:
    return SessionRecord(
        "session",
        "example",
        CONFIG.name,
        "/project",
        SessionSource.LAUNCHED,
        PaneRef("test", "%1"),
        "test",
        None,
        False,
        datetime(2025, 1, 1, tzinfo=UTC),
        launch_args=args,
        agent_id=CID,
    )


def test_only_declared_values() -> None:
    assert launch_options(["--model", "--effort", "high"], CONFIG) == []
    assert launch_options(["--model=small"], CONFIG.model_copy(update={"option_values": []})) == []


@pytest.mark.parametrize("mode", ["bypass", "PLAN", "plan --auto"])
def test_only_explicit_plan_survives(mode: str) -> None:
    assert launch_options(["--mode", mode], CONFIG) == []
    assert launch_options(["--mode=" + mode], CONFIG) == []
    assert launch_options(["--mode=plan", "-i", "text"], CONFIG) == ["--mode", "plan"]
    assert launch_options(["--mode", "plan", "--mode", mode], CONFIG) == ["--mode", "plan"]


@pytest.mark.parametrize("mode", ["plan", "accept-edits", "auto"])
def test_current_mode_and_recovered_mode_are_distinct(mode: str) -> None:
    config = CONFIG.model_copy(
        update={"permission_modes": [PermissionMode(id=mode, label=mode, args=["--mode", mode])]}
    )
    args = ["--mode", mode, "--model", "small"]
    saved = stored_options([*args, "-i", "private"], config, None)
    assert saved == args and mode_of(saved, config) == mode
    assert launch_options(["--mode=" + mode], config) == ["--mode", mode]
    again = example_record(saved)
    resumed = resume_args(again, config)
    expected = args if mode == "plan" else args[2:]
    assert resumed == [*expected, *config.resume, CID]
    after = stored_options(resumed, config, again)
    assert after == expected and mode_of(after, config) == ("plan" if mode == "plan" else None)
    assert again.launch_args == args
    assert stored_options([], config.model_copy(update={"processes": None}), again) == args


def test_bypass_permission_flag_is_displayed_but_never_replayed() -> None:
    config = CONFIG.model_copy(
        update={
            "permission_modes": [
                PermissionMode(id="bypass", label="Bypass permissions", args=["--dangerously-skip-permissions"])
            ]
        }
    )
    args = ["--dangerously-skip-permissions", "--model", "small"]
    saved = stored_options([*args, "-i", "private"], config, None)
    assert saved == args and mode_of(saved, config) == "bypass"
    again = example_record(saved)
    resumed = resume_args(again, config)
    assert resumed == ["--model", "small", *config.resume, CID]
    after = stored_options(resumed, config, again)
    assert after == ["--model", "small"] and mode_of(after, config) is None
