"""Claude Code's own tabbed panels (/config, /status, /usage, /permissions), opened by the owner: the agent asks
nothing. The session keeps the agent's state (idle, or working behind it), nobody is told it needs them, no choices
are read off the panel, what is typed waits until it closes, and Deny closes it (Esc)."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.models import PANEL, AgentState
from muxtower.runtimes.spec import RuleConfig, load_runtimes
from muxtower.sessions.live import HookState, ScreenState, merge
from muxtower.sessions.models import StateSource
from tests import screens
from tests.fakes import FakeTmux

PANELS = [screens.PANEL_CONFIG, screens.PANEL_STATUS, screens.PANEL_USAGE, screens.PANEL_CONFIG_BOXED_SEARCH,
          screens.PANEL_PERMISSIONS]  # fmt: skip


def claude():  # type: ignore[no-untyped-def]
    return load_runtimes(None)["claude-code"]


@pytest.mark.parametrize("screen", PANELS)
def test_a_tabbed_panel_is_a_panel_with_no_choices(screen: str) -> None:
    found = claude().classify(screen)
    assert (found.state, found.rule, found.kind) == (AgentState.IDLE, "panel-tabs", PANEL)
    assert found.options == [] and found.menu is None


def test_a_question_with_tabs_is_no_panel() -> None:
    # AskUserQuestion's questions are tabs too ("← ☐ Database  ☐ Auth  ✔ Submit →"): still the question.
    screen = "▔" * 100 + "\n← ☐ Database  ☐ Auth  ☐ Cache  ✔ Submit →\n\nWhich database?\n❯ 1. SQLite\n  2. Postgres\n"
    screen += "\nEnter to select · ↑/↓ to navigate · Esc to cancel\n"
    found = claude().classify(screen)
    assert (found.state, found.kind) == (AgentState.NEEDS_ANSWER, None)
    assert [o.label for o in found.options] == ["SQLite", "Postgres"]


def test_tab_words_quoted_above_the_input_box_are_no_panel() -> None:
    screen = "▔" * 100 + "\n  Settings  Status   Config   Usage   Stats\n\n" + screens.IDLE_BOX
    assert claude().classify(screen).kind is None


def test_a_panel_rule_cannot_ask() -> None:
    with pytest.raises(ValueError):
        RuleConfig(name="p", state=AgentState.NEEDS_ANSWER, kind=PANEL, pattern="x")


def _panel(since: float) -> ScreenState:
    return ScreenState(claude().classify(screens.PANEL_CONFIG), screens.PANEL_CONFIG, since)


def test_the_state_is_the_agents_and_the_panel_is_said() -> None:
    shown = _panel(100.0)
    alone = merge(None, shown, 101.0)
    assert (alone.state, alone.source, alone.matched_rule) == (AgentState.IDLE, StateSource.SCREEN, "panel-tabs")
    assert alone.pending is not None and (alone.pending.kind, alone.pending.options) == (PANEL, [])
    # Opened while it works: it works on behind the panel, and no turn ends for it.
    working = merge(HookState(AgentState.BUSY, at=99.0), shown, 101.0, busy_stale=60, busy_stale_hidden=600)
    assert (working.state, working.source) == (AgentState.BUSY, StateSource.HOOK)
    assert working.pending is not None and working.pending.kind == PANEL
    # A prompt a hook still reports wins over it.
    asked = merge(HookState(AgentState.NEEDS_PERMISSION, at=100.5, tool_name="Bash"), shown, 101.0)
    assert asked.state == AgentState.NEEDS_PERMISSION and asked.pending is not None and asked.pending.kind is None


def test_a_panel_needs_nobody_holds_what_is_typed_and_deny_closes_it(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.IDLE_BOX
    app.state.monitor.tick()
    pane.screen = screens.PANEL_CONFIG
    result = app.state.monitor.tick()
    session = client.get("/v1/sessions", headers=auth).json()[0]
    assert result.attention == []  # no push
    assert session["state"] == "idle" and not session["needs_attention"] and not session["needs_you"]
    assert session["pending"]["kind"] == "panel" and session["pending"]["options"] == []

    sid = session["id"]
    pane.sent.clear()
    url = f"/v1/sessions/{sid}/input"
    assert client.post(url, json={"text": "also do X", "enter": True}, headers=auth).status_code == 202
    assert pane.sent == []  # it would have gone into the settings search, its Enter changed a setting
    assert client.post(f"/v1/sessions/{sid}/approve", json={}, headers=auth).status_code == 409
    assert client.post(f"/v1/sessions/{sid}/deny", headers=auth).status_code == 200
    assert pane.sent == [("key", "Escape")]
    pane.screen = screens.IDLE_BOX
    app.state.monitor.tick()
    assert client.get("/v1/sessions", headers=auth).json()[0]["pending"] is None


# The menu parser, for any runtime: lines in a list that are never a choice.


def _labels(screen: str, runtime=None, notes: bool = False) -> list[str]:  # type: ignore[no-untyped-def]
    menu = (runtime or claude()).parse_menu(screen, notes)
    assert menu is not None
    return [o.label for o in menu.options]


def test_a_scroll_hint_is_no_choice() -> None:
    assert _labels("Pick a model\n ❯ Opus\n   Sonnet\n   Haiku\n   ↓ 4 more\n") == ["Opus", "Sonnet", "Haiku"]
    assert _labels("Pick a model\n   ↑ 2 more\n ❯ Opus\n   Sonnet\n") == ["Opus", "Sonnet"]
    assert _labels("Pick a model\n ❯ Opus\n   Sonnet\n   3 more below\n") == ["Opus", "Sonnet"]


def test_a_search_field_is_no_choice() -> None:
    assert _labels("Resume session\n   ⌕ Search…\n ❯ Fix the login bug\n   Plan the launch\n") == [
        "Fix the login bug",
        "Plan the launch",
    ]


def test_a_note_among_settings_is_no_choice_where_a_rule_reads_settings() -> None:
    screen = (
        "  ❯ Auto-compact                  on\n"
        "    Show tips                     on\n"
        "    Thinking mode                 on\n"
        "    Thinking can't be turned off for this model\n"
        "    Verbose output                off\n"
    )
    assert len(_labels(screen)) == 5  # not asked for (`menu_notes` off): every line is kept
    assert _labels(screen, notes=True) == [
        "Auto-compact                  on",
        "Show tips                     on",
        "Thinking mode                 on",
        "Verbose output                off",
    ]


def test_choices_without_values_are_all_kept() -> None:
    assert _labels("Pick one\n ❯ Resume\n   Start a new conversation\n   Cancel\n") == [
        "Resume",
        "Start a new conversation",
        "Cancel",
    ]


def test_the_real_config_list_reads_no_note_hint_or_search() -> None:
    labels = _labels(screens.PANEL_CONFIG, notes=True)  # nothing reads it (a panel), but the parser can
    assert len(labels) == 29 and labels[0].startswith("Auto-compact ")
    assert not any("Thinking can't" in label or "more" in label or "Search" in label for label in labels)


def test_another_runtimes_menu_skips_them_too(tmp_path: Path) -> None:
    (tmp_path / "x.toml").write_text('name = "x"\nbinary = "x"\n[menu]\ncursor = ">"\n')
    rt = load_runtimes(tmp_path)["x"]
    assert _labels("Pick one\n  ⌕ filter\n  > first\n    second\n    ↓ 9 more\n", rt) == ["first", "second"]


PERMISSION_ALIGNED = """\
● Bash(cp build/app.js  dist/app.js)
────────────────────────────────────────────────
 Bash command

   cp build/app.js  dist/app.js

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, allow  cp build/*  during this session
   3. Yes, allow  cp dist/*   during this session
   4. Yes, allow  cp src/*    during this session
   5. Yes, allow  cp lib/*    during this session
   6. No, and tell Claude what to do differently (esc)
"""


def test_a_permission_menu_with_aligned_gaps_keeps_every_choice() -> None:
    # Labels with an aligned double space look like a list of settings; one without would be a "note".
    found = claude().classify(PERMISSION_ALIGNED)
    assert found.state == AgentState.NEEDS_PERMISSION
    assert [o.key for o in found.options] == ["1", "2", "3", "4", "5", "6"]
    assert found.options[0].label == "Yes" and found.options[5].label.startswith("No, and tell Claude")
    # Read as a list of settings, its "No" would be a note: why that is a rule's to ask for.
    assert [o.key for o in claude().parse_menu(PERMISSION_ALIGNED, True).options] == ["1", "2", "3", "4", "5"]


def test_a_rule_reads_notes_only_when_it_says_so(tmp_path: Path) -> None:
    rule = '[[rules]]\nname = "settings"\nstate = "needs_answer"\npattern = "Settings list"\nlast_lines = 10\n'
    for flag, count in (("", 4), ("menu_notes = true\n", 3)):
        (tmp_path / "x.toml").write_text('name = "x"\nbinary = "x"\n' + rule + flag)
        screen = "Settings list\n ❯ Show tips      on\n   Reduce motion  off\n   A remark about them\n"
        screen += "   Verbose        off\n"
        assert len(load_runtimes(tmp_path)["x"].classify(screen).options) == count


def _panel_session(app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux):  # type: ignore[no-untyped-def]
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = screens.PANEL_CONFIG
    app.state.monitor.tick()
    pane.sent.clear()
    return pane, client.get("/v1/sessions", headers=auth).json()[0]["id"]


def test_closing_a_panel_reads_the_pane_once(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    pane, sid = _panel_session(app, client, auth, tmux)
    reads: list[bool] = []
    capture = tmux.capture
    monkeypatch.setattr(tmux, "capture", lambda *a, **k: reads.append(True) or capture(*a, **k))
    assert client.post(f"/v1/sessions/{sid}/deny", headers=auth).status_code == 200
    assert len(reads) == 1 and pane.sent == [("key", "Escape")]
    pane.screen = screens.PERMISSION  # a prompt: denied after the same one read
    reads.clear()
    pane.sent.clear()
    assert client.post(f"/v1/sessions/{sid}/deny", headers=auth).status_code == 200
    assert len(reads) == 1 and pane.sent == [("key", "Escape")]


def test_a_runtime_says_how_its_panel_closes(tmp_path: Path) -> None:
    shipped = (Path(__file__).parents[1] / "src/muxtower/runtimes/defaults/claude-code.toml").read_text()
    assert [s.key for s in claude().panel_close] == ["Escape"]
    own = tmp_path / "claude-code.toml"
    own.write_text(shipped.replace('close = [{ key = "Escape" }]', 'close = [{ key = "q" }]'))
    assert [s.key for s in load_runtimes(tmp_path)["claude-code"].panel_close] == ["q"]
    no_section = shipped.replace("[panel]\n", "").replace('close = [{ key = "Escape" }]\n', "")
    replaced = 'replace = ["panel.close"]\n' + no_section  # left out, an overlay keeps the shipped close keys
    own.write_text(replaced.replace('send = [{ key = "Escape" }]', 'send = [{ key = "C-c" }]'))
    assert [s.key for s in load_runtimes(tmp_path)["claude-code"].panel_close] == ["C-c"]  # its deny keys
