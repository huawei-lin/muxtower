"""Ghost text in an agent's input box (a placeholder, a suggested prompt) is not typed text: told apart by how it is
drawn and where the cursor is (`[submit.ghost]`, `runtimes/ghost.py`), while real text there still refuses a send.
Every capture here is made up."""

import logging
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from muxtower.runtimes.ghost import GhostConfig, cells, ghost_only
from muxtower.runtimes.spec import Runtime, load_runtimes
from tests.fakes import FakeTmux
from tests.test_submit import CJK, launch

RULE = "─" * 60
FOOTER = "  ⏵⏵ auto mode on (shift+tab to cycle)"
GLYPH = "\x1b[39m❯\u00a0"  # Claude Code's box line starts so; the box text begins in cell 2
BOX_ROW = 3  # the box line's row in `screen`


def screen(*box_lines: str) -> str:
    return "\n".join(["● Done: the tests pass.", "", RULE, *box_lines, RULE, FOOTER]) + "\n"


@pytest.fixture(scope="module")
def claude() -> Runtime:
    return load_runtimes(None)["claude-code"]


GREYS = "[submit.ghost]\ncolours = [90]\npalette = [244, 246, 248]\nrgb_grey = [96, 200]\n"


@pytest.fixture(scope="module")
def greys(tmp_path_factory: pytest.TempPathFactory) -> Runtime:
    """Claude Code with an owner's overlay that declares grey colours too (none is shipped: none was seen)."""
    folder = tmp_path_factory.mktemp("greys")
    (folder / "claude-code.toml").write_text('name = "claude-code"\n' + GREYS)
    return load_runtimes(folder)["claude-code"]


# As Claude Code 2.1.353 was seen to draw them, and the structure around them a capture can have.
GHOSTS = {
    "faint": GLYPH + "\x1b[2mwrite a test for the date parser\x1b[0m",
    "inverse first grapheme, then faint": GLYPH + "\x1b[7mw\x1b[0;2mrite a test\x1b[0m",
    "own blank cursor cell, then faint": GLYPH + "\x1b[7m \x1b[0m\x1b[2mwrite a test\x1b[0m",
    "wide CJK": GLYPH + "\x1b[2m给日期解析补一个单元测试\x1b[0m",
    "cut with an ellipsis, its reset on the next line": GLYPH + "\x1b[2mwrite a test for t…",
}
# Grey by colour: only a runtime that declares the colour reads these as ghosts.
COLOUR_GHOSTS = {
    "bright black": GLYPH + "\x1b[90mwrite a test for the date parser\x1b[39m",
    "256 grey": GLYPH + "\x1b[38;5;246mwrite a test for the date parser\x1b[39m",
    "truecolour grey": GLYPH + "\x1b[38;2;153;153;153mwrite a test for the date parser\x1b[39m",
    "inverse first grapheme, then grey": GLYPH + "\x1b[7mw\x1b[0;38;5;244mrite a test\x1b[39m",
    "wide CJK grey": GLYPH + "\x1b[38;5;248m给日期解析补一个单元测试\x1b[39m",
}


@pytest.mark.parametrize("line", GHOSTS.values(), ids=GHOSTS.keys())
def test_a_ghost_with_the_cursor_on_its_first_cell_is_an_empty_box(claude: Runtime, line: str) -> None:
    assert claude.typed_text(screen(line), (2, BOX_ROW)) == ""


def test_a_ghost_wrapped_over_two_lines_is_an_empty_box(claude: Runtime, greys: Runtime) -> None:
    two = (GLYPH + "\x1b[2mwrite a test for the date parser and", "  \x1b[2mrun it\x1b[0m")
    assert claude.typed_text(screen(*two), (2, BOX_ROW)) == ""
    grey = (GLYPH + "\x1b[38;5;246mwrite a test for the date parser and", "  \x1b[38;5;246mrun it\x1b[39m")
    assert greys.typed_text(screen(*grey), (2, BOX_ROW)) == ""


@pytest.mark.parametrize("line", COLOUR_GHOSTS.values(), ids=COLOUR_GHOSTS.keys())
def test_grey_by_colour_is_typed_as_shipped_and_a_ghost_where_declared(
    claude: Runtime, greys: Runtime, line: str
) -> None:
    """A draft in such a grey with the cursor moved to its start (Home) must not read as empty: no colour is shipped."""
    assert claude.typed_text(screen(line), (2, BOX_ROW))
    assert greys.typed_text(screen(line), (2, BOX_ROW)) == ""


TYPED = {
    "plain": GLYPH + "write a test\x1b[7m \x1b[0m",
    "plain with a ghost tail": GLYPH + "write\x1b[38;5;246m a test for the date parser\x1b[39m",
    "plain then a faint hint": GLYPH + "/rename \x1b[2m[name]\x1b[0m",
    "a colour that is not grey": GLYPH + "\x1b[38;2;200;60;60mwrite a test\x1b[39m",
    "256 colour not declared": GLYPH + "\x1b[38;5;2mwrite a test\x1b[39m",
    "grey then something plain on the line": GLYPH + "\x1b[38;5;246mwrite a test\x1b[39m   ↵ send",
    "a second inverse cell": GLYPH + "\x1b[7mw\x1b[0;38;5;246mrite\x1b[7m \x1b[0m",
    "two graphemes under the cursor": GLYPH + "\x1b[7mwr\x1b[0;38;5;246mite\x1b[39m",
    "an escape it cannot read": GLYPH + "\x1b[38;5;246mwrite\x1b[3Ca test\x1b[39m",
    "a picture pasted in": GLYPH + "\x1b[38;5;246m[Image #1]\x1b[39m",
    "wide CJK typed": GLYPH + "给日期解析补一个单元测试\x1b[7m \x1b[0m",
}


@pytest.mark.parametrize("line", TYPED.values(), ids=TYPED.keys())
def test_text_typed_there_still_holds_the_box(claude: Runtime, greys: Runtime, line: str) -> None:
    assert claude.typed_text(screen(line), (2, BOX_ROW))
    assert greys.typed_text(screen(line), (2, BOX_ROW))


def test_a_long_typed_message_wrapped_over_lines_holds_the_box(claude: Runtime, greys: Runtime) -> None:
    lines = (GLYPH + "please write a test for the date parser and", "  run it against the fixtures\x1b[7m \x1b[0m")
    assert (
        claude.typed_text(screen(*lines), (2, BOX_ROW))
        == "please write a test for the date parser and\n  run it against the fixtures "
    )
    grey_then_typed = (GLYPH + "\x1b[38;5;246mwrite a test for the date parser and", "  \x1b[39mrun it")
    assert greys.typed_text(screen(*grey_then_typed), (2, BOX_ROW))


@pytest.mark.parametrize(
    "cursor",
    [None, (34, BOX_ROW), (3, BOX_ROW), (2, BOX_ROW + 1), (2, BOX_ROW - 1)],
    ids=["unknown", "after the text", "one cell in", "a row below", "a row above"],
)
def test_ghost_styled_text_without_the_cursor_on_its_first_cell_is_typed(
    claude: Runtime, greys: Runtime, cursor: tuple[int, int] | None
) -> None:
    """A draft can be drawn so too: only with the cursor where a ghost has it is it taken for one (`placeholder`,
    the shipped faint rule from before, still reads a faint line alone, as it did)."""
    assert greys.typed_text(screen(COLOUR_GHOSTS["256 grey"]), cursor) == "write a test for the date parser"
    faint_wrapped = (GLYPH + "\x1b[2mwrite a test for the date parser and", "  \x1b[2mrun it\x1b[0m")
    assert claude.typed_text(screen(*faint_wrapped), cursor)


def test_an_empty_box_is_empty(claude: Runtime) -> None:
    assert claude.typed_text(screen(GLYPH), None) == ""
    assert claude.typed_text(screen(GLYPH + "\x1b[7m \x1b[0m"), (2, BOX_ROW)) == ""


def test_the_faint_placeholder_reads_as_before_without_a_cursor(claude: Runtime) -> None:
    assert claude.typed_text(screen(GHOSTS["faint"]), None) == ""


def test_cells_count_wide_and_combining_characters() -> None:
    assert (cells("❯\u00a0"), cells("给日"), cells("e\u0301"), cells("›")) == (2, 4, 1, 1)


def test_the_cursor_is_counted_in_cells_after_a_wide_glyph() -> None:
    ghost = GhostConfig(colours=[90])
    raw = ["给 \x1b[90mtry this\x1b[39m"]
    assert ghost_only(ghost, raw, 0, 2, 0, (3, 0))
    assert not ghost_only(ghost, raw, 0, 2, 0, (2, 0))


def test_without_a_cursor_check_the_style_alone_decides() -> None:
    ghost = GhostConfig(palette=[244], cursor_at_start=False)
    assert ghost_only(ghost, ["> \x1b[38;5;244mtry this\x1b[39m"], 0, 2, 0, None)
    assert not ghost_only(ghost, ["> \x1b[38;5;244mtry\x1b[39m this"], 0, 2, 0, None)
    unfaint = GhostConfig(palette=[244], faint=False, cursor_at_start=False)
    assert not ghost_only(unfaint, ["> \x1b[2mtry this\x1b[0m"], 0, 2, 0, None)
    assert not ghost_only(ghost, ["> "], 0, 2, 0, None)  # nothing visible: not a ghost (an empty box is read before)


def test_a_ghost_without_a_style_or_with_a_wrong_one_does_not_load() -> None:
    for bad in (
        {"faint": False},
        {"colours": [38]},
        {"palette": [256]},
        {"rgb_grey": [200, 100]},
        {"rgb_grey": [1, 2, 3]},
        {"cursor_at_start": "yes"},
    ):
        with pytest.raises(ValidationError):
            GhostConfig.model_validate(bad)


def test_a_bad_ghost_goes_alone_and_the_box_is_still_checked(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    own = tmp_path / "own"
    own.mkdir()
    (own / "boxy.toml").write_text(
        'name = "boxy"\nbinary = "boxy"\n'
        "[submit]\nbox = '^> ([^\\n]*)\\n-{8,}\\Z'\n"
        "[submit.ghost]\ncolours = [12]\n"
    )
    overlay = tmp_path / "overlay"
    overlay.mkdir()
    (overlay / "claude-code.toml").write_text('name = "claude-code"\n[submit.ghost]\npalette = [999]\n')
    with caplog.at_level(logging.ERROR, "muxtower.runtimes"):
        boxy = load_runtimes(own)["boxy"]
        overlaid = load_runtimes(overlay)["claude-code"]
    assert boxy.config.submit is not None and boxy.config.submit.ghost is None
    assert boxy.typed_text("> \x1b[90mtry this\x1b[39m\n--------\n", (2, 0)) == "try this"
    assert "ignoring [submit.ghost] in runtime file" in caplog.text
    shipped = load_runtimes(None)["claude-code"].config.submit
    assert overlaid.config.submit is not None and shipped is not None and overlaid.config.submit.ghost == shipped.ghost


def test_an_overlay_can_add_a_colour(tmp_path: Path) -> None:
    (tmp_path / "claude-code.toml").write_text('name = "claude-code"\n[submit.ghost]\npalette = [117]\n')
    runtime = load_runtimes(tmp_path)["claude-code"]
    assert runtime.typed_text(screen(GLYPH + "\x1b[38;5;117mwrite a test\x1b[39m"), (2, BOX_ROW)) == ""
    assert runtime.typed_text(screen(GHOSTS["faint"]), (2, BOX_ROW)) == ""  # the shipped faint is kept
    assert runtime.typed_text(screen(COLOUR_GHOSTS["256 grey"]), (2, BOX_ROW))  # only what it declares


def test_runtimes_without_a_ghost_read_grey_text_as_typed() -> None:
    codex = load_runtimes(None)["codex"]
    footer = "\n\n  gpt-5.5 default · ~/projects/web\n"
    assert codex.config.submit is not None and codex.config.submit.ghost is None
    assert codex.typed_text("› \x1b[38;5;246mAsk Codex to do anything\x1b[39m" + footer, (2, 0)) == (
        "Ask Codex to do anything"
    )


def test_a_ghost_in_the_box_lets_a_message_go_and_typed_text_refuses_it(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    url = f"/v1/sessions/{sid}/input"
    for ghost in GHOSTS.values():
        pane.ansi, pane.cursor = screen(ghost), (2, BOX_ROW)
        pane.sent.clear()
        res = client.post(url, json={"text": CJK, "enter": True}, headers=auth)
        assert res.status_code == 204, (ghost, res.text)
        assert pane.sent == [("paste", CJK), ("key", "Enter")]
    for typed in (TYPED["plain"], TYPED["plain with a ghost tail"]):
        pane.ansi, pane.cursor = screen(typed), (2, BOX_ROW)
        pane.sent.clear()
        res = client.post(url, json={"text": CJK, "enter": True}, headers=auth)
        assert res.status_code == 409 and "already holds text" in res.json()["detail"] and pane.sent == []
    pane.ansi, pane.cursor = screen(COLOUR_GHOSTS["256 grey"]), (2, BOX_ROW)  # grey by colour: not shipped
    assert client.post(url, json={"text": CJK, "enter": True}, headers=auth).status_code == 409
    faint_wrapped = (GLYPH + "\x1b[2mwrite a test for the date parser and", "  \x1b[2mrun it\x1b[0m")
    pane.ansi, pane.cursor = screen(*faint_wrapped), (40, BOX_ROW + 1)  # faint, the cursor after it: a draft
    assert client.post(url, json={"text": CJK, "enter": True}, headers=auth).status_code == 409
