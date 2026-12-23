"""Only a current menu can authorize input. A draft can quote the whole question."""

import asyncio

import pytest
from fastapi import FastAPI

from muxtower.approval.auto import AutoApprover
from muxtower.errors import Conflict
from muxtower.matching import TIMED_OUT
from muxtower.runtimes.models import APPROVABLE_STATES
from muxtower.sessions.models import UpdateSession
from tests import screens
from tests.fakes import FakePane, FakeTmux


def draft(extra: int = 0) -> str:
    return (
        "› Summarize this example\n"
        "  Would you like to run the following command?\n"
        "  Yes, proceed\n"
        "  No\n" + "  More context\n" * extra + "\n  default"
    )


def quoted_choices(extra: int) -> str:
    return "› Review the following example\n" + "  Context\n" * extra + screens.CODEX_QUOTED_CHOICES


def setup_auto(app: FastAPI, tmux: FakeTmux) -> tuple[str, FakePane, AutoApprover]:
    pane = tmux.add_pane("default", "work", "codex")
    pane.screen = screens.CODEX_IDLE
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    app.state.directory.local.update(record.id, UpdateSession(auto_approve=True))
    return record.id, pane, AutoApprover(app.state.approvals, app.state.mcp.session_tools.audit)


@pytest.mark.parametrize(
    "text",
    [
        draft(),
        draft(25),
        "› Edit summary\n  and check spelling\n\n  default",
        quoted_choices(0),
        quoted_choices(50),
        quoted_choices(0).replace("  default", "default"),
        quoted_choices(50).replace("  default", "default"),
        screens.CODEX_FRAMED_DRAFT,
        screens.CODEX_FRAMED_DRAFT.replace("› Review this example", "› 1. look at this"),
        screens.CODEX_FRAMED_DRAFT.replace("  $ echo hi\n", "  • quoted\n  ──────────\n" + "  more\n" * 40),
        screens.CODEX_FRAMED_SCROLLED_DRAFT,
    ],
    ids=[
        "short",
        "tall",
        "ordinary",
        "quoted-cursor",
        "beyond-submit-window",
        "footer",
        "tall-footer",
        "framed",
        "framed-numbered",
        "framed-tall",
        "framed-scrolled",
    ],
)
def test_no_approval_from_a_draft(app: FastAPI, tmux: FakeTmux, text: str) -> None:
    sid, pane, auto = setup_auto(app, tmux)
    pane.screen = text
    tick = app.state.monitor.tick()
    runtime = app.state.sessions.runtimes["codex"]
    asyncio.run(auto._try(sid))
    assert not pane.sent
    assert sid not in tick.attention
    assert runtime.classify(text).state not in APPROVABLE_STATES
    assert runtime.parse_menu(text) is None
    for strict in (True, False):
        with pytest.raises(Conflict):
            auto.approvals.approve(sid, None, strict)
    assert not pane.sent


@pytest.mark.parametrize("automatic", [True, False])
def test_current_menu_below_history_still_works(app: FastAPI, tmux: FakeTmux, automatic: bool) -> None:
    sid, pane, auto = setup_auto(app, tmux)
    pane.screen = "› Plan the launch\n\n• Reading files\n\n" + screens.CODEX_COMMAND
    assert sid in app.state.monitor.tick().attention
    if automatic:
        asyncio.run(auto._try(sid))
    else:
        auto.approvals.approve(sid, None, strict=True)
    assert pane.sent == [("key", "Enter")]


def test_a_dialog_right_under_the_owners_message_is_live(app: FastAPI, tmux: FakeTmux) -> None:
    """Nothing at a line's start between them, as Codex 0.179 draws it: a message above is no draft."""
    sid, pane, auto = setup_auto(app, tmux)
    pane.screen = screens.CODEX_COMMAND_UNDER_MESSAGE
    assert sid in app.state.monitor.tick().attention
    found = app.state.sessions.runtimes["codex"].classify(pane.screen)
    assert [o.key for o in found.options] == ["1", "2", "3"] and found.box_missing
    asyncio.run(auto._try(sid))
    assert pane.sent == [("key", "Enter")]


@pytest.mark.parametrize("dialog", [screens.CODEX_PLAN, screens.CODEX_QUESTION], ids=["plan", "question"])
def test_words_in_a_past_message_never_make_a_plan_or_question_a_permission(
    app: FastAPI, tmux: FakeTmux, dialog: str
) -> None:
    sid, pane, auto = setup_auto(app, tmux)
    pane.screen = "› Explain this\n  Would you like to run the following command?\n\n" + dialog
    assert sid in app.state.monitor.tick().attention
    assert app.state.sessions.runtimes["codex"].classify(pane.screen).rule in ("plan-review", "question")
    asyncio.run(auto._try(sid))
    assert not pane.sent


def test_a_framed_composer_is_made_out_whatever_its_draft_says(app: FastAPI) -> None:
    runtime = app.state.sessions.runtimes["codex"]
    for text in (screens.CODEX_FRAMED_DRAFT, screens.CODEX_FRAMED_SCROLLED_DRAFT, screens.CODEX_IMAGE_DRAFT):
        lines = text.rstrip().splitlines()
        assert runtime.box_at(lines) == next(i for i, line in enumerate(lines) if line.startswith("›"))
        assert runtime.classify(text).box_shown


def test_redraw_before_approval(app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch) -> None:
    sid, pane, auto = setup_auto(app, tmux)
    pane.screen = screens.CODEX_COMMAND
    app.state.monitor.tick()
    assert auto._eligible(sid)
    pane.screen = draft()

    async def refresh(_: float) -> None:
        app.state.monitor.tick()

    monkeypatch.setattr(asyncio, "sleep", refresh)
    asyncio.run(auto._try(sid))
    assert not pane.sent
    assert not auto._eligible(sid)


def test_uncertain_composer_blocks_approval(app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch) -> None:
    sid, pane, auto = setup_auto(app, tmux)
    pane.screen = screens.CODEX_COMMAND
    runtime = app.state.sessions.runtimes["codex"]
    monkeypatch.setattr(runtime.submit_box, "search", lambda _: TIMED_OUT)
    with pytest.raises(Conflict):
        auto.approvals.approve(sid, None, strict=True)
    assert not pane.sent
