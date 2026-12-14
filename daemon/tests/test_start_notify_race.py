"""A session started with its pushes asked for (MCP start_session `notify`) can show a prompt before the start
has set them: a folder to trust, a permission. Its alert waits for the start, and then goes by the level asked
for, from its very first screen (`PushService.starting`). Made-up data only."""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.infra.tmux import PaneRef
from tests import screens
from tests.fakes import FakeTmux
from tests.test_agent_started_notify import Hub
from tests.test_trust_dialog import trust_screen

PROMPTS = {"trust": trust_screen(120), "permission": screens.PERMISSION, "question": screens.QUESTION}


def alerts(hub: Hub, sid: str) -> int:
    return sum(1 for _, body in hub.sender.sent if json.loads(body).get("session_id") == sid)


def prompt_at_once(hub: Hub, screen: str, seen: list[tuple[str, int]]) -> None:
    """Its first screen is the prompt, read and dispatched while the start still waits for it to run (as the
    monitor and the push loop do, from their own threads)."""
    started = hub.tmux.started

    def first_screen(pane: PaneRef) -> str | None:
        hub.tmux.pane(pane).screen = screen
        record = next(r for r in hub.app.state.sessions.repo.list() if r.pane.pane_id == pane.pane_id)
        hub.app.state.monitor.tick()
        seen.append((record.id, hub.app.state.push.notify(record.id)))
        return started(pane)

    hub.tmux.started = first_screen  # type: ignore[method-assign]


@pytest.mark.parametrize("prompt", PROMPTS)
def test_started_with_notify_off_it_alerts_for_nothing_from_its_first_screen(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, prompt: str
) -> None:
    hub = Hub(make_app, tmp_path, tmux)
    seen: list[tuple[str, int]] = []
    prompt_at_once(hub, PROMPTS[prompt], seen)
    sid = hub.start("probe", notify="off")
    assert seen == [(sid, 0)]  # held while it starts
    assert hub.view(sid)["notify"] == "off" and hub.view(sid)["needs_attention"]
    assert alerts(hub, sid) == 0  # and not sent once its level is set
    assert hub.ask(sid) == 0 and alerts(hub, sid) == 0  # nor for any prompt after


@pytest.mark.parametrize("asked", [None, "needs", "all"])
def test_a_held_alert_goes_once_the_start_has_set_a_level_that_wants_it(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, asked: str | None
) -> None:
    hub = Hub(make_app, tmp_path, tmux)
    seen: list[tuple[str, int]] = []
    prompt_at_once(hub, PROMPTS["trust"], seen)
    sid = hub.start("probe", **({"notify": asked} if asked else {}))
    assert seen == [(sid, 0)]
    assert alerts(hub, sid) == 1  # held, not lost


def test_a_session_there_before_the_start_alerts_meanwhile(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    hub = Hub(make_app, tmp_path, tmux)
    seen: list[tuple[str, int]] = []
    started = hub.tmux.started

    def lead_asks(pane: PaneRef) -> str | None:
        seen.append((hub.lead_id, hub.ask(hub.lead_id)))
        return started(pane)

    hub.tmux.started = lead_asks  # type: ignore[method-assign]
    hub.start("probe", notify="off")
    assert seen == [(hub.lead_id, 1)]  # only a session new since the start began waits
