"""Claude Code's suggested next prompt, faint in its empty input line: read, and sent as it is (→, Enter)."""

import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.spec import Runtime, load_runtimes
from tests import screens
from tests.fakes import FakeTmux

PLAIN = re.compile(r"\x1b\[[0-9;]*m")


def test_the_suggestion_is_the_faint_text_of_the_empty_input_line() -> None:
    claude: Runtime = load_runtimes(None)["claude-code"]
    assert claude.suggestion_line_of(PLAIN.sub("", screens.SUGGESTION_ANSI)) == "yes, open it"
    assert claude.suggestion_of(screens.SUGGESTION_ANSI) == "yes, open it"
    assert claude.suggestion_of(screens.TYPED_ANSI) is None  # typed there: drawn plain, no suggestion
    assert claude.suggestion_of(screens.SUGGESTION_ANSI.replace("yes, open it", "")) is None

    # Claude Code 2.1.347+ draws an inverse-video cursor on the first character followed by combined dim `\x1b[0;2m`.
    assert claude.suggestion_of(screens.INVERSE_SUGGESTION_ANSI) == "yes, open it"
    inverse_cjk = screens.SUGGESTION_ANSI.replace(
        "\x1b[2myes, open it\x1b[0m", "\x1b[7m帮\x1b[0;2m我补充单元测试\x1b[0m"
    )
    assert claude.suggestion_of(inverse_cjk) == "帮我补充单元测试"
    # Inverse cursor on typed text (no dim after it), truecolor/256-color index 2, or a faint hint after typed words.
    for not_suggested in (
        "\x1b[7my\x1b[0mes, open it",
        "\x1b[38;2;200;200;200myes, open it\x1b[0m",
        "\x1b[38;5;2myes, open it\x1b[0m",
        "/rename \x1b[2m[name]\x1b[0m",
    ):
        screen = screens.SUGGESTION_ANSI.replace("\x1b[2myes, open it\x1b[0m", not_suggested)
        assert claude.suggestion_of(screen) is None, not_suggested


def test_a_hint_never_hides_the_rest_of_a_draft() -> None:
    claude = load_runtimes(None)["claude-code"]
    for draft in (
        "\x1b[7my\x1b[0;2m",  # cursor on the last typed letter, then dim but no hint
        "\x1b[7my\x1b[0;2m   ",
        "\x1b[7my\x1b[0;2;22mes",  # intensity reset in the same sequence
        "\x1b[2my\x1b[022mes",  # a zero-padded intensity reset
        "\x1b[7;27my\x1b[0;2mes",  # inverse reset
        "\x1b[7myes\x1b[0;2m, open it",
        "\x1b[7my\x1b[0;2mes\x1b[0m, open it",
        "\x1b[2myes\x1b[22m, open it",
        "\x1b[2myes\x1b[7m,\x1b[27m open it",
        "\x1b[48;5;7my\x1b[0;2mes",  # colour 7 is not inverse
        "\x1b[7my\x1b[0;58;2;2;7;2mes",  # RGB underline colour is not dim
        "\x1b[2m[Image #1] yes, open it",
        "\x1b[2myes, open it\x1b[0m\n  more text",
    ):
        screen = screens.SUGGESTION_ANSI.replace("\x1b[2myes, open it", draft)
        assert claude.suggestion_of(screen) is None, draft
        assert claude.typed_text(screen) == PLAIN.sub("", draft), draft


@pytest.mark.parametrize(
    "suggestion", [screens.SUGGESTION_ANSI, screens.INVERSE_SUGGESTION_ANSI], ids=["dim", "cursor"]
)
def test_it_is_listed_and_sent_as_it_is_once_read_again(
    suggestion: str, app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = PLAIN.sub("", suggestion)
    pane.ansi = suggestion
    app.state.monitor.tick()
    session = client.get("/v1/sessions", headers=auth).json()[0]
    assert session["suggestion"] == "yes, open it"
    url = f"/v1/sessions/{session['id']}/suggestion"
    assert client.post(url, headers=auth, json={"text": "something else"}).status_code == 409
    assert pane.sent == []
    assert client.post(url, headers=auth, json={"text": "yes, open it"}).status_code == 204
    assert pane.sent == [("key", "Right"), ("key", "Enter")]

    pane.sent.clear()  # the same words typed since (drawn plain): read again on sending, nothing sent
    pane.screen, pane.ansi = PLAIN.sub("", screens.TYPED_ANSI), screens.TYPED_ANSI
    assert client.post(url, headers=auth, json={"text": "yes, open it"}).status_code == 409
    assert pane.sent == []
    typed = screens.TYPED_ANSI.replace("yes, open it", "no, wait")  # other words typed: listed as none
    pane.screen, pane.ansi = PLAIN.sub("", typed), typed
    app.state.monitor.tick()
    assert client.get("/v1/sessions", headers=auth).json()[0]["suggestion"] is None

    pane.screen, pane.ansi = screens.PERMISSION, screens.PERMISSION  # a dialog: none
    app.state.monitor.tick()
    assert client.get("/v1/sessions", headers=auth).json()[0]["suggestion"] is None


def test_a_named_session_has_its_name_in_the_boxs_top_rule_and_still_its_suggestion() -> None:
    # Claude Code draws a named session's name into the rule above its input line ("──── checkout ─").
    claude: Runtime = load_runtimes(None)["claude-code"]
    named = screens.SUGGESTION_ANSI.replace(
        f"\x1b[38;5;244m{screens.RULE}\n", f"\x1b[38;5;244m{'─' * 40} checkout ─\n", 1
    )
    assert claude.box_at(PLAIN.sub("", named).rstrip().splitlines()) is not None
    assert claude.suggestion_of(named) == "yes, open it"
